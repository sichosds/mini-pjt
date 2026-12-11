"""위키 커버리지: 소스 코드 중 어떤 위키 페이지도 다루지 않는 파일·폴더를 찾는다. 모델을 부르지 않는다.

- 소스 파일 목록: 로컬 체크아웃(config 의 source_path, `git ls-tree`)이 있으면 그것을, 없으면 `gh api` 의 트리 조회를 쓴다.
- "다룸"의 기준 두 가지:
  ① 페이지 frontmatter `sources` 에 해당(정확한 파일, `/` 로 끝나는 폴더, `*` 글롭)
  ② 페이지의 `- 근거:` 줄에 그 파일 경로가 인용됨
- 문서화 대상이 아닌 파일은 config 의 `coverage_exclude` 로 뺀다(기본: 테스트·문서·점 파일·lock·__init__.py).
- 폴더별 커버리지와 다루지 않는 파일 목록을 보여 준다. 새 페이지를 쓸 곳을 정할 때 쓴다(규약 3-4).

실행(위키 루트에서): python .wiki-kit/wiki_coverage.py [--depth 2] [--all] [--json] [--html [파일]] [--open]
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wikikit_html as H  # noqa: E402
from wikikit_common import (  # noqa: E402
    DEFAULT_ROOT, EVIDENCE, gh, git, list_pages, load_config, parse_frontmatter, read_text, source_dir, source_matches,
    utf8_console,
)

_PATHLIKE = re.compile(r"`([^`\s]+?)(?::\d+(?:-\d+)?)?`")


def source_files(root: Path, cfg: Dict[str, Any]) -> List[str]:
    """소스 레포의 파일 목록(레포 루트 기준 경로)."""
    src = source_dir(root, cfg)
    if src:
        return [x for x in git(["ls-tree", "-r", "--name-only", cfg.get("source_ref") or "HEAD"], src).splitlines() if x]
    repo = cfg.get("source_repo") or ""
    if not repo:
        raise RuntimeError("config.json 에 source_path(로컬 체크아웃)나 source_repo 가 있어야 소스 파일 목록을 알 수 있습니다")
    out = gh(["api", f"repos/{repo}/git/trees/{cfg.get('source_branch') or 'main'}?recursive=1",
              "--jq", '.tree[] | select(.type=="blob") | .path'], cfg)
    return [x for x in out.splitlines() if x]


def excluded(path: str, patterns: List[str]) -> bool:
    """coverage_exclude 에 해당하는지(전체 경로 또는 파일 이름으로 맞춘다)."""
    name = path.rsplit("/", 1)[-1]
    return source_matches(path, patterns) or any(fnmatch.fnmatch(name, p) for p in patterns if "/" not in p)


def page_refs(root: Path, cfg: Dict[str, Any]) -> Dict[str, Dict[str, List[str]]]:
    """페이지별 {"sources": [...], "evidence": [...]}(근거 줄에 인용된 경로)."""
    out: Dict[str, Dict[str, List[str]]] = {}
    for rel in list_pages(root, cfg):
        try:
            text = read_text(root / rel)
        except (UnicodeDecodeError, OSError):
            continue
        fm, _, _ = parse_frontmatter(text)
        src = (fm or {}).get("sources") or []
        evidence = []
        for line in text.splitlines():
            m = EVIDENCE.match(line)
            if m:
                evidence += [p for p in _PATHLIKE.findall(m.group(1)) if "/" in p or "." in p]
        out[rel] = {"sources": src if isinstance(src, list) else [src], "evidence": evidence}
    return out


def folder_of(path: str, depth: int) -> str:
    parts = path.split("/")[:-1]
    return "/".join(parts[:depth]) + "/" if parts else "(루트)"


def coverage(root: Path, depth: int = 2) -> Dict[str, Any]:
    """커버리지 계산. 반환: files·covered·covered_by(파일→페이지)·folders·uncovered·pages·dangling_sources."""
    cfg = load_config(root)
    files = [f for f in source_files(root, cfg) if not excluded(f, cfg.get("coverage_exclude") or [])]
    refs = page_refs(root, cfg)
    covered: Dict[str, List[str]] = {}
    for f in files:
        pages = [p for p, r in refs.items() if source_matches(f, r["sources"]) or f in r["evidence"]]
        if pages:
            covered[f] = pages
    folders: "OrderedDict[str, Dict[str, int]]" = OrderedDict()
    for f in sorted(files):
        d = folders.setdefault(folder_of(f, depth), {"files": 0, "covered": 0})
        d["files"] += 1
        d["covered"] += 1 if f in covered else 0
    uncovered = sorted(f for f in files if f not in covered)
    known = set(files)
    dangling = {p: [s for s in r["sources"] if s and not s.endswith("/") and not any(c in s for c in "*?[") and s not in known
                    and not excluded(s, cfg.get("coverage_exclude") or [])]
                for p, r in refs.items()}
    return {"files": len(files), "covered": len(covered), "covered_by": covered, "folders": folders, "uncovered": uncovered,
            "pages": len(refs), "dangling_sources": {p: v for p, v in dangling.items() if v}}


def format_text(r: Dict[str, Any], show_all: bool = False) -> str:
    """사람이 읽는 출력."""
    pct = (r["covered"] / r["files"]) if r["files"] else 0
    lines = [f"위키 커버리지: 소스 파일 {r['files']}개 중 {r['covered']}개({pct:.0%})를 페이지 {r['pages']}개가 다룹니다", "",
             "폴더별(다룸/전체):"]
    width = max([len(k) for k in r["folders"]] + [4])
    for folder, d in sorted(r["folders"].items(), key=lambda kv: (kv[1]["covered"] / kv[1]["files"], kv[0])):
        bar = "█" * round(10 * d["covered"] / d["files"]) + "·" * (10 - round(10 * d["covered"] / d["files"]))
        lines.append(f"  {folder.ljust(width)}  {bar}  {d['covered']}/{d['files']}")
    if r["uncovered"]:
        shown = r["uncovered"] if show_all else r["uncovered"][:40]
        lines += ["", f"다루지 않는 파일 {len(r['uncovered'])}개" + ("" if show_all or len(r["uncovered"]) <= 40 else " (앞 40개, 전체는 --all)") + ":"]
        lines += [f"  - {f}" for f in shown]
        lines += ["", "새 페이지가 필요하면 규약 3-4 절차로 만들고 sources 에 경로를 넣으세요. 문서화 대상이 아니면 config 의 coverage_exclude 에 추가하세요."]
    if r["dangling_sources"]:
        lines += ["", "sources 에 있지만 소스에 없는 파일(이름이 바뀌었거나 지워졌을 수 있음):"]
        lines += [f"  - {p}: {', '.join(v)}" for p, v in sorted(r["dangling_sources"].items())]
    return "\n".join(lines)


def to_html(r: Dict[str, Any], root_name: str = "") -> str:
    """HTML 리포트(파일 하나, 외부 자원 없음)."""
    pct = (r["covered"] / r["files"]) if r["files"] else 0
    body = H.stats([(f"{pct:.0%}", "커버리지"), (r["files"], "소스 파일(제외 규칙 적용 후)"), (r["covered"], "위키가 다루는 파일"),
                    (len(r["uncovered"]), "다루지 않는 파일"), (r["pages"], "위키 페이지")])
    rows = []
    for folder, d in sorted(r["folders"].items(), key=lambda kv: (kv[1]["covered"] / kv[1]["files"], kv[0])):
        ratio = d["covered"] / d["files"]
        rows.append([f'<span class="mono">{H.e(folder)}</span>', H.bar(ratio), H.e(f"{ratio:.0%}"), H.e(f"{d['covered']}/{d['files']}")])
    body += H.card("폴더별 커버리지", H.table(["폴더", "", "비율", "다룸/전체"], rows, numeric=(2, 3)), right="낮은 순",
                   desc="페이지 frontmatter sources 에 해당하거나 '- 근거:' 줄에 인용된 파일을 '다룸'으로 셉니다.")
    groups: "OrderedDict[str, List[str]]" = OrderedDict()
    for f in r["uncovered"]:
        groups.setdefault(folder_of(f, 99), []).append(f.rsplit("/", 1)[-1])
    body += H.card("다루지 않는 파일", H.group_list(list(groups.items())), right=f"{len(r['uncovered'])}개",
                   desc="새 페이지는 규약 3-4 절차로 만들고 sources 에 경로를 넣으세요. 문서화 대상이 아니면 config.json 의 coverage_exclude 에 추가하세요.")
    by_page: Dict[str, List[str]] = {}
    for f, pages in r.get("covered_by", {}).items():
        for p in pages:
            by_page.setdefault(p, []).append(f)
    prow = [[f'<span class="mono">{H.e(p)}</span>', H.e(len(fs)), '<span class="mono">' + "<br>".join(H.e(x) for x in sorted(fs)[:8])
             + (f' <span class="muted">외 {len(fs) - 8}개</span>' if len(fs) > 8 else "") + "</span>"]
            for p, fs in sorted(by_page.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
    body += H.card("페이지별 다루는 파일", H.table(["페이지", "파일 수", "파일"], prow, numeric=(1,)) if prow else '<p class="empty">없음</p>',
                   right=f"{len(prow)}개 페이지")
    if r["dangling_sources"]:
        drow = [[f'<span class="mono">{H.e(p)}</span>', '<span class="mono">' + "<br>".join(H.e(x) for x in v) + "</span>"]
                for p, v in sorted(r["dangling_sources"].items())]
        body += H.card("소스에 없는 sources", H.table(["페이지", "sources 항목"], drow), right=f"{len(drow)}개 페이지",
                       desc="이름이 바뀌었거나 지워졌을 수 있습니다. 페이지의 sources 를 고치세요.")
    sub = f"{root_name} · 소스 파일 {r['files']}개 중 {r['covered']}개를 위키 페이지 {r['pages']}개가 다룹니다"
    return H.page("위키 커버리지", sub, body, "wiki_coverage.py")


def main() -> int:
    """명령줄 진입점."""
    utf8_console()
    ap = argparse.ArgumentParser(description="소스 코드 중 위키가 다루지 않는 곳 찾기")
    ap.add_argument("--depth", type=int, default=2, help="폴더별 집계 깊이(기본 2)")
    ap.add_argument("--all", action="store_true", help="다루지 않는 파일을 모두 보인다")
    ap.add_argument("--json", action="store_true", help="JSON 으로 출력")
    ap.add_argument("--html", nargs="?", const="", default=None, metavar="파일",
                    help="HTML 리포트로 저장(파일을 안 주면 .wiki-kit/reports/coverage.html)")
    ap.add_argument("--open", action="store_true", help="HTML 저장 후 브라우저로 연다")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    args = ap.parse_args()
    root = Path(args.root).resolve()
    try:
        r = coverage(root, max(1, args.depth))
    except RuntimeError as e:
        print(f"실패: {e}")
        return 1
    if args.html is not None or args.open:
        path = H.write_report(root, "coverage", to_html(r, root.name), args.html or None, args.open)
        print(f"HTML 리포트: {path}")
        return 0
    print(json.dumps(r, ensure_ascii=False, indent=1) if args.json else format_text(r, args.all))
    return 0


if __name__ == "__main__":
    sys.exit(main())
