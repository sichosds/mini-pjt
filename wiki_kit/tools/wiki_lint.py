"""위키 형식 점검기. 에이전트가 위키를 고친 뒤 반드시 돌리고, 오류가 0 이 될 때까지 고친다(규약: `.claude/rules/wiki-kit.md`).

실행(위키 루트에서):
  python .wiki-kit/wiki_lint.py                 바뀐 페이지만(작업 트리 vs HEAD, 새 파일 포함) — 기본
  python .wiki-kit/wiki_lint.py --base origin/main   그 ref 이후 바뀐 페이지(커밋한 뒤 확인할 때)
  python .wiki-kit/wiki_lint.py --all           모든 페이지(기존 위키 현황 파악용)
  python .wiki-kit/wiki_lint.py 경로.md ...      지정한 페이지
종료 코드: 오류가 있으면 1, 없으면 0. 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wikikit_common import (  # noqa: E402
    DEFAULT_ROOT, EVIDENCE, FENCE, ID_LIKE, LOG_LINE, SPECULATION, WIKILINK, git, headings, is_page, list_pages,
    load_config, parse_frontmatter, read_text, sections, source_dir, utf8_console,
)

_PR = re.compile(r"^(?:PR\s*)?#(\d+)$", re.I)
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_CODE = re.compile(r"^([^\s:]+?)(?::(\d+)(?:\s*[-~]\s*(\d+))?)?$")


class Report:
    """점검 결과 모음."""

    def __init__(self) -> None:
        self.items: List[Tuple[str, str, int, str, str]] = []  # (수준, 경로, 줄, 코드, 설명)

    def add(self, level: str, path: str, line: int, code: str, msg: str) -> None:
        self.items.append((level, path, line, code, msg))

    @property
    def errors(self) -> int:
        return sum(1 for x in self.items if x[0] == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for x in self.items if x[0] == "warning")


class SourceRepo:
    """소스 코드 로컬 체크아웃에서 파일 존재·줄 수를 조회한다(결과 캐시)."""

    def __init__(self, path: Optional[Path], ref: str) -> None:
        self.path, self.ref = path, ref
        self._lines: Dict[str, int] = {}

    def line_count(self, rel: str) -> int:
        """파일 줄 수. 소스에 없으면 -1."""
        if rel not in self._lines:
            try:
                self._lines[rel] = len(git(["show", f"{self.ref}:{rel}"], self.path).splitlines()) if self.path else -1
            except RuntimeError:
                self._lines[rel] = -1
        return self._lines[rel]


# ── 대상 파일 ────────────────────────────────────────────────────


def changed_files(root: Path, base: str) -> Tuple[List[str], Set[str]]:
    """base 이후 바뀐 파일(작업 트리 변경·새 파일 포함)과 그중 새로 생긴 파일. 위키 루트 기준 경로."""
    changed = set(git(["diff", "--name-only", base, "--"], root).split("\n"))
    added = set(git(["diff", "--name-only", "--diff-filter=A", base, "--"], root).split("\n"))
    untracked = set(git(["ls-files", "--others", "--exclude-standard"], root).split("\n"))
    return sorted(x for x in (changed | untracked) if x), {x for x in (added | untracked) if x}


def old_version(root: Path, base: str, rel: str) -> Optional[str]:
    """base 시점의 파일 내용. 없으면 None."""
    out = git(["show", f"{base}:{rel}"], root, check=False)
    tracked = git(["ls-tree", "--name-only", base, "--", rel], root, check=False).strip()
    return out if tracked else None


# ── 페이지 점검 ──────────────────────────────────────────────────


def lint_page(rel: str, text: str, cfg: Dict[str, Any], rep: Report, src: SourceRepo, names: Set[str],
              old: Optional[str], is_new: bool, index_text: Optional[str]) -> None:
    """페이지 하나를 점검한다."""
    fm, fm_lines, fm_errors = parse_frontmatter(text)
    for e in fm_errors:
        rep.add("error", rel, 1, "frontmatter", e)
    if fm is None:
        rep.add("error", rel, 1, "frontmatter", "frontmatter(`---` 로 감싼 머리말)가 없습니다. 규약의 페이지 틀대로 title·tags·status·sources·updated 를 쓰세요")
        fm = {}
    else:
        _lint_frontmatter(rel, fm, cfg, rep)

    h1 = [(ln, t) for ln, lv, t in headings(text) if lv == 1]
    if len(h1) != 1:
        rep.add("error", rel, h1[1][0] + 1 if len(h1) > 1 else 1, "h1", f"`# 제목` 은 한 개여야 합니다(지금 {len(h1)}개)")

    exempt = {x.lower() for x in cfg["evidence_exempt_titles"]}
    seen_ids: Dict[str, int] = {}
    for sec in sections(text):
        ln = sec["line"] + 1
        body = [x for x in sec["lines"] if x.strip()]
        if not body:
            rep.add("error", rel, ln, "empty_section", f"`{sec['title'][:40]}` 섹션이 비어 있습니다. 내용을 쓰거나 섹션을 지우세요")
            continue
        if sec["id"]:
            if sec["id"] in seen_ids:
                rep.add("error", rel, ln, "duplicate_id", f"규칙 ID {sec['id']} 가 이 페이지에 두 번 있습니다")
            seen_ids[sec["id"]] = ln
        elif ID_LIKE.match(sec["raw_title"]):
            rep.add("warning", rel, ln, "malformed_id", f"`{sec['raw_title'][:30]}` 는 규칙 ID 형식(CR-SQL-001)이 아닙니다. ID 를 새로 만들거나 고치지 마세요")
        has_ev = any(EVIDENCE.match(x) for x in sec["lines"])
        has_spec = any(SPECULATION.match(x) for x in sec["lines"])
        if not has_ev and not has_spec and sec["title"].lower() not in exempt:
            rep.add("error", rel, ln, "no_evidence", f"`{sec['title'][:40]}` 섹션에 `- 근거:` 줄도 `> [!추측]` 표기도 없습니다. 코드·PR 로 확인한 사실이면 근거를, 아니면 추측으로 표기하세요")
        for i, line in enumerate(sec["lines"]):
            m = EVIDENCE.match(line)
            if m:
                _lint_evidence(rel, sec["line"] + 2 + i, m.group(1), rep, src)

    _lint_speculation_words(rel, text, fm_lines, cfg, rep)
    for m in WIKILINK.finditer(_strip_code(text)):
        target = m.group(1).strip()
        if target and Path(target).stem.lower() not in names and target.lower() not in names:
            rep.add("warning", rel, text.count("\n", 0, m.start()) + 1, "broken_link", f"`[[{target}]]` 가 가리키는 페이지가 없습니다")
    if old is not None:
        _lint_id_changes(rel, old, text, rep)
    if is_new and index_text is not None:
        stem = Path(rel).stem
        if stem not in index_text and rel not in index_text:
            rep.add("warning", rel, 1, "not_in_index", f"새 페이지가 {cfg['index_file']} 에 없습니다. 목록에 추가하세요")


def _lint_frontmatter(rel: str, fm: Dict[str, Any], cfg: Dict[str, Any], rep: Report) -> None:
    for key in cfg["required_frontmatter"]:
        if key not in fm or fm[key] in ("", None):
            if not (key in ("tags", "sources") and fm.get(key) == []):
                rep.add("error", rel, 1, "frontmatter", f"frontmatter 에 `{key}` 가 없습니다")
    status = fm.get("status", "")
    if status and status not in cfg["status_values"]:
        rep.add("error", rel, 1, "frontmatter", f"status 는 {' | '.join(cfg['status_values'])} 중 하나여야 합니다(지금 `{status}`)")
    upd = fm.get("updated", "")
    if upd:
        try:
            date.fromisoformat(str(upd))
        except ValueError:
            rep.add("error", rel, 1, "frontmatter", f"updated 는 YYYY-MM-DD 형식이어야 합니다(지금 `{upd}`)")
    for key in ("tags", "sources"):
        if key in fm and not isinstance(fm[key], list):
            rep.add("error", rel, 1, "frontmatter", f"`{key}` 는 목록이어야 합니다(예: `{key}: [가, 나]`)")
    if status == "verified":
        vc = str(fm.get("verified_commit", ""))
        if not _SHA.match(vc):
            rep.add("error", rel, 1, "frontmatter", "status 가 verified 면 verified_commit(코드와 대조한 소스 커밋 SHA 7~40자리)이 있어야 합니다")
        if not fm.get("sources"):
            rep.add("error", rel, 1, "frontmatter", "status 가 verified 면 sources(이 페이지가 설명하는 소스 파일·폴더)가 있어야 합니다")


def _lint_evidence(rel: str, line_no: int, value: str, rep: Report, src: SourceRepo) -> None:
    tokens = [t.strip().strip("`").strip() for t in re.split(r"[,，、]", value) if t.strip()]
    if not tokens:
        rep.add("error", rel, line_no, "evidence", "`- 근거:` 뒤가 비어 있습니다")
        return
    for tok in tokens:
        if _PR.match(tok) or _SHA.match(tok):
            continue
        m = _CODE.match(tok)
        if not m or ("/" not in tok and "." not in tok):
            rep.add("warning", rel, line_no, "evidence", f"근거 `{tok[:40]}` 의 형식을 알 수 없습니다. `경로:줄`, `PR #번호`, 커밋 SHA 중 하나로 쓰세요")
            continue
        if not src.path:
            continue
        path, start, end = m.group(1), m.group(2), m.group(3)
        n = src.line_count(path)
        if n < 0:
            rep.add("error", rel, line_no, "evidence", f"근거 파일 `{path}` 가 소스 코드({src.ref})에 없습니다")
        elif start and max(int(start), int(end or start)) > n:
            rep.add("error", rel, line_no, "evidence", f"근거 `{tok}` 의 줄 번호가 파일 길이({n}줄)를 넘습니다")


def _lint_speculation_words(rel: str, text: str, fm_lines: int, cfg: Dict[str, Any], rep: Report) -> None:
    words = cfg["speculation_words"]
    in_fence = False
    for i, line in enumerate(text.splitlines()):
        if i < fm_lines:
            continue
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence or SPECULATION.match(line) or EVIDENCE.match(line):
            continue
        hit = next((w for w in words if w in line), None)
        if hit:
            rep.add("warning", rel, i + 1, "speculation", f"추측성 표현 `{hit}` 이 `> [!추측]` 표기 밖에 있습니다. 확인한 사실이면 근거를 달고, 아니면 추측으로 표기하세요")


def _lint_id_changes(rel: str, old: str, new: str, rep: Report) -> None:
    """기존 규칙 ID 는 바꾸거나 지우지 않는다: 같은 제목의 ID 가 바뀌면 오류, 사라지면 경고."""
    old_ids = {s["title"]: s["id"] for s in sections(old) if s["id"]}
    new_by_title = {s["title"]: (s["id"], s["line"] + 1) for s in sections(new)}
    new_ids = {s["id"] for s in sections(new) if s["id"]}
    for title, oid in old_ids.items():
        if title in new_by_title and new_by_title[title][0] != oid:
            rep.add("error", rel, new_by_title[title][1], "id_changed", f"`{title[:30]}` 의 규칙 ID 가 {oid} 에서 바뀌었습니다. 기존 ID 는 그대로 두세요")
        elif oid not in new_ids:
            rep.add("warning", rel, 1, "id_removed", f"규칙 ID {oid}(`{title[:30]}`) 섹션이 사라졌습니다. 기능이 없어져 지운 것이면 log.md 에 이유를 남기세요")


def _strip_code(text: str) -> str:
    out, in_fence = [], False
    for line in text.splitlines(keepends=True):
        if FENCE.match(line):
            in_fence = not in_fence
            out.append(line)
        else:
            out.append(re.sub(r"[^\n]", " ", line) if in_fence else line)
    return "".join(out)


# ── log.md 점검 ─────────────────────────────────────────────────


def lint_log(rel: str, lines: List[Tuple[int, str]], cfg: Dict[str, Any], rep: Report) -> None:
    """log.md 의 (새로 생긴) `## ` 줄이 `## [YYYY-MM-DD] 작업 | 내용` 형식인지. sync-pr 은 PR 번호와 `until <시각>` 이 있어야 한다."""
    for ln, line in lines:
        if not line.startswith("## "):
            continue
        m = LOG_LINE.match(line.rstrip())
        if not m:
            rep.add("error", rel, ln, "log", "로그 줄은 `## [YYYY-MM-DD] 작업 | 내용` 형식이어야 합니다")
            continue
        op, body = m.group(2), m.group(3)
        if op not in cfg["log_ops"]:
            rep.add("warning", rel, ln, "log", f"알 수 없는 작업 이름 `{op}` (쓸 수 있는 것: {', '.join(cfg['log_ops'])})")
        if op == "sync-pr" and (not re.search(r"#\d+", body) or not re.search(r"\buntil \d{4}-\d{2}-\d{2}T[\d:]+Z?", body)):
            rep.add("error", rel, ln, "log", "sync-pr 줄에는 반영한 PR 번호(#번호)와 `until <마지막 merge 시각, 예: 2026-12-10T09:12:00Z>` 가 있어야 합니다")


def added_lines(root: Path, base: str, rel: str) -> List[Tuple[int, str]]:
    """base 이후 이 파일에 새로 생긴 줄 [(줄 번호, 내용)]. 추적되지 않은 파일이면 모든 줄."""
    old = old_version(root, base, rel)
    new = read_text(root / rel).splitlines()
    if old is None:
        return list(enumerate(new, 1))
    import difflib

    out = []
    sm = difflib.SequenceMatcher(a=old.splitlines(), b=new, autojunk=False)
    for tag, _, _, j1, j2 in sm.get_opcodes():
        if tag in ("insert", "replace"):
            out += [(j + 1, new[j]) for j in range(j1, j2)]
    return out


# ── 실행 ────────────────────────────────────────────────────────


def lint(root: Path, paths: Optional[List[str]] = None, all_pages: bool = False, base: str = "HEAD") -> Tuple[Report, int]:
    """점검을 실행해 (결과, 검사한 페이지 수)를 돌려준다."""
    cfg = load_config(root)
    rep = Report()
    src = SourceRepo(source_dir(root, cfg), cfg.get("source_ref") or "HEAD")
    if cfg.get("source_path") and not src.path:
        rep.add("warning", cfg["source_path"], 0, "config", "source_path 가 git 체크아웃이 아니어서 근거 파일·줄 검사를 건너뜁니다")
    is_git = (root / ".git").exists()
    new_files: Set[str] = set()
    if is_git and not git(["rev-parse", "--verify", "--quiet", base], root, check=False).strip():
        is_git = False  # 커밋이 하나도 없는 레포 등: 비교할 기준이 없으면 전체를 새 파일로 본다
    if paths:
        targets = [_rel(root, x) for x in paths]
    elif all_pages or not is_git:
        targets = list_pages(root, cfg) + ([cfg["log_file"]] if (root / cfg["log_file"]).exists() else [])
        all_pages = True
    else:
        targets, new_files = changed_files(root, base)
    names = {Path(p).stem.lower() for p in root.rglob("*.md")}
    for rel in list_pages(root, cfg):
        try:
            fm, _, _ = parse_frontmatter(read_text(root / rel))
            if fm and fm.get("title"):
                names.add(str(fm["title"]).lower())
        except (UnicodeDecodeError, OSError):
            pass
    index_path = root / cfg["index_file"]
    index_text = read_text(index_path) if index_path.exists() else None
    checked = 0
    for rel in targets:
        p = root / rel
        if not p.exists():
            continue
        if rel == cfg["log_file"]:
            try:
                lines = list(enumerate(read_text(p).splitlines(), 1)) if (all_pages or not is_git) else added_lines(root, base, rel)
            except UnicodeDecodeError:
                rep.add("error", rel, 0, "encoding", "UTF-8 로 저장해야 합니다")
                continue
            lint_log(rel, lines, cfg, rep)
            continue
        if not is_page(rel, cfg):
            continue
        checked += 1
        try:
            text = read_text(p)
        except UnicodeDecodeError:
            rep.add("error", rel, 0, "encoding", "UTF-8 로 저장해야 합니다")
            continue
        old = old_version(root, base, rel) if is_git else None
        lint_page(rel, text, cfg, rep, src, names, old, rel in new_files, index_text)
    return rep, checked


def _rel(root: Path, given: str) -> str:
    """명령줄로 받은 경로를 위키 루트 기준 경로로 바꾼다(현재 폴더 기준 → 위키 루트 기준 순으로 찾는다)."""
    p = Path(given)
    if not p.is_absolute():
        p = Path.cwd() / given if (Path.cwd() / given).exists() else root / given
    try:
        return p.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return given


def format_report(rep: Report, checked: int, scope: str) -> str:
    """사람(과 에이전트)이 읽을 결과."""
    lines = [f"위키 점검({scope}): 페이지 {checked}개"]
    order = {"error": 0, "warning": 1}
    for level, path, line, code, msg in sorted(rep.items, key=lambda x: (order[x[0]], x[1], x[2])):
        where = f"{path}:{line}" if line else path
        lines.append(f"[{'오류' if level == 'error' else '경고'}] {where} ({code}) {msg}")
    tail = f"결과: 오류 {rep.errors} · 경고 {rep.warnings}"
    if rep.errors:
        tail += " — 오류를 모두 고친 뒤 다시 실행하세요"
    elif not rep.items:
        tail += " — 통과"
    lines.append(tail)
    return "\n".join(lines)


def main() -> int:
    """명령줄 진입점."""
    utf8_console()
    ap = argparse.ArgumentParser(description="위키 형식 점검(표준 라이브러리만 사용)")
    ap.add_argument("paths", nargs="*", help="점검할 페이지(없으면 바뀐 페이지)")
    ap.add_argument("--all", action="store_true", help="모든 페이지")
    ap.add_argument("--base", default="HEAD", help="이 ref 이후 바뀐 페이지를 점검(기본 HEAD = 커밋 전 변경)")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="위키 루트(기본: .wiki-kit 의 부모 폴더)")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    try:
        rep, checked = lint(root, args.paths, args.all, args.base)
    except RuntimeError as e:
        print(f"점검하지 못했습니다: {e}")
        return 2
    scope = "지정 파일" if args.paths else ("전체" if args.all else f"{args.base} 이후 바뀐 파일")
    print(format_report(rep, checked, scope))
    return 1 if rep.errors else 0


if __name__ == "__main__":
    sys.exit(main())
