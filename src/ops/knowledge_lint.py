"""지식 문서(사내 위키 .md) 점검: RAG 적재 전에 규칙 ID 중복·형식 오류·빈 섹션 같은 문제를 찾는다.

임베딩·모델을 부르지 않는다. `scripts/lint_knowledge.py` 와 `scripts/reindex.py`(적재 전 점검)가 쓴다.
- 오류(error): 적재·인용 검증이 틀어지는 문제. reindex 는 오류가 있으면 멈춘다(`--force` 로 무시).
- 경고(warning): 검색 품질이 떨어질 수 있는 문제. 출력만 한다.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from src.core.settings import Settings, get_settings
from src.retriever import _WIKILINK, _RULE_HEADING, _outline, _split_frontmatter, apply_speculation, heading_lines, iter_knowledge_files

# 규칙 ID 를 쓰려 한 것 같지만 형식(`CR-SQL-001`)이 맞지 않는 제목: `CR-SQL-1`, `cr-sql-001`, `[CR-SQL-001]`, `FD_AP_001`
_ID_LIKE = re.compile(r"^\[?([A-Za-z]{2,4})[-_]([A-Za-z]{2,4})[-_](\d{1,4})\]?(?=\s|$|[.:)\]])")
_NON_KNOWLEDGE_TITLES = {"개요", "목차", "변경 이력", "변경이력", "참고", "참고 자료", "관련 문서", "history", "changelog", "toc"}


def _issue(level: str, code: str, path: str, message: str, line: int = 0) -> dict[str, Any]:
    return {"level": level, "code": code, "path": path, "line": line, "message": message}


def lint_knowledge(root: Path | str | None = None, settings: Settings | None = None) -> dict[str, Any]:
    """지식 폴더를 점검해 {"errors": [...], "warnings": [...], "stats": {...}} 를 돌려준다.

    문제 하나는 {"level", "code", "path", "line"(1부터, 모르면 0), "message"} 이다.
    점검 항목: 읽기 실패(UTF-8 아님) · 규칙 ID 중복 · ID 형식 오류 · 규칙 문서인데 ID 없는 섹션 ·
    빈 섹션 · 너무 긴 섹션 · 같은 파일 안 제목 중복 · 깨진 `[[링크]]` · 내용 없는 파일 · `##` 없이 긴 문서.
    """
    s = settings or get_settings()
    root = Path(root) if root is not None else Path(s.knowledge_dir)
    issues: list[dict[str, Any]] = []
    stats = {"files": 0, "sections": 0, "with_id": 0, "without_id": 0, "speculations": 0, "stale_pages": 0}
    if not root.is_dir():
        return {"errors": [_issue("error", "no_dir", str(root), "지식 폴더가 없습니다")], "warnings": [], "stats": stats}

    files, _ = iter_knowledge_files(root, s)
    stats["files"] = len(files)
    # [[링크]] 대상이 될 수 있는 이름: 모든 .md(제외 파일 포함)의 파일 이름(확장자 없이)과 frontmatter title
    names = {p.stem.lower() for p in root.glob("**/*.md")}
    id_where: dict[str, list[str]] = defaultdict(list)
    for md in files:
        rel = md.relative_to(root).as_posix()
        try:
            raw = md.read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, OSError) as e:
            issues.append(_issue("error", "unreadable", rel, f"읽지 못했습니다({type(e).__name__}). UTF-8 로 저장해 주세요. 이 파일은 적재에서 빠집니다"))
            continue
        meta, _ = _split_frontmatter(raw)
        if meta.get("title"):
            names.add(meta["title"].lower())
        issues += _lint_file(rel, raw, s, id_where, stats, root)
        for m in _WIKILINK.finditer(_strip_code(raw)):
            target = m.group(1).strip()
            if target and Path(target).stem.lower() not in names and target.lower() not in names:
                issues.append(_issue("warning", "broken_link", rel, f"`[[{target}]]` 가 가리키는 문서를 찾지 못했습니다", _line_of(raw, m.start())))

    for rid, where in sorted(id_where.items()):
        if len(where) > 1:
            path, _, line = where[1].rpartition(":")
            issues.append(_issue("error", "duplicate_id", path, f"규칙 ID {rid} 가 여러 곳에 있습니다: {', '.join(where)}. 인용이 어느 문서를 가리키는지 모호해집니다", int(line)))
    return {"errors": [i for i in issues if i["level"] == "error"], "warnings": [i for i in issues if i["level"] == "warning"], "stats": stats}


def _lint_file(rel: str, raw: str, s: Settings, id_where: dict[str, list[str]], stats: dict[str, int], root: Path) -> list[dict[str, Any]]:
    """파일 하나의 제목·섹션을 점검한다."""
    out: list[dict[str, Any]] = []
    heads = heading_lines(raw)
    meta, text = _split_frontmatter(raw)
    stats["speculations"] += apply_speculation(text, "keep")[1]
    if meta.get("status", "").lower() == "stale":
        stats["stale_pages"] += 1
        how = {"mark": "조각마다 재확인 전 표시를 붙여 적재합니다", "drop": "적재하지 않습니다", "keep": "표시 없이 그대로 적재합니다"}[s.knowledge_stale]
        out.append(_issue("warning", "stale_page", rel, f"status: stale(코드 변경 뒤 재확인 전) 문서입니다. KNOWLEDGE_STALE={s.knowledge_stale}: {how}"))
    body = "\n".join(ln for ln in text.splitlines() if not re.match(r"^#\s+", ln)).strip()
    h2 = [(i, t) for i, lv, t in heads if lv == 2]
    if not body:
        out.append(_issue("warning", "empty_file", rel, "내용이 없습니다(frontmatter·제목만 있음). 검색 조각이 만들어지지 않습니다"))
        return out
    if not h2:
        if len(body) > s.knowledge_max_chars:
            out.append(_issue("warning", "no_sections", rel, f"`##` 섹션 없이 {len(body)}자입니다. 문단 단위로 잘려 검색이 거칠어집니다. `##` 로 나누는 것을 권합니다"))
        return out

    _, sections = _outline(text, 2)
    split_parents = _split_parents(root, rel)
    seen: dict[str, int] = {}
    missing: list[str] = []
    for (line_no, title), (_, sec_body) in zip(h2, sections):
        title = title.strip()
        if not sec_body.strip() and title in split_parents:
            continue  # 규칙 ID 부여기가 소제목을 `##` 로 승격해 비게 된 부모(묶음 제목)다. 조각이 만들어지지 않으며 정상이다
        stats["sections"] += 1
        m = _RULE_HEADING.match(title)
        if m:
            stats["with_id"] += 1
            id_where[m.group(1)].append(f"{rel}:{line_no + 1}")
        else:
            stats["without_id"] += 1
            like = _ID_LIKE.match(title)
            if like:
                out.append(_issue("warning", "malformed_id", rel, f"`{title[:40]}` 는 규칙 ID 형식(예: CR-SQL-001, 대문자·3자리 번호)이 아니어서 ID 로 인식되지 않습니다", line_no + 1))
            elif title.lower() not in _NON_KNOWLEDGE_TITLES and sec_body.strip():
                missing.append(title)
        key = title.lower()
        seen[key] = seen.get(key, 0) + 1
        if seen[key] == 2:
            out.append(_issue("warning", "duplicate_title", rel, f"같은 제목 `{title[:40]}` 가 두 번 이상 나옵니다. 조각 id 에 (2) 같은 번호가 붙어 인용이 불안정해집니다", line_no + 1))
        if not sec_body.strip():
            out.append(_issue("warning", "empty_section", rel, f"`{title[:40]}` 섹션이 비어 있습니다", line_no + 1))
        elif len(sec_body.strip()) > s.knowledge_max_chars:
            out.append(_issue("warning", "long_section", rel, f"`{title[:40]}` 섹션이 {len(sec_body.strip())}자로 길어 `###`·문단 단위로 나뉘어 적재됩니다", line_no + 1))
    if missing:
        has_ids = any(_RULE_HEADING.match(t.strip()) for _, t in h2)
        why = "같은 파일의 다른 섹션에는 ID 가 있습니다" if has_ids else "규칙 ID 가 없으면 인용이 `경로#제목` 이 되어 제목을 고칠 때 깨집니다"
        out.append(_issue("warning", "missing_id", rel, f"규칙 ID 없는 섹션 {len(missing)}개({why}). `scripts/assign_rule_ids` 로 부여할 수 있습니다"))
    return out


def _split_parents(root: Path, rel: str) -> set[str]:
    """규칙 ID 부여 기록(`.rule_ids.json`)에서 이 파일의 '소제목을 승격한 부모 섹션' 제목을 읽는다. 기록이 없으면 빈 집합."""
    import json

    p = root / ".rule_ids.json"
    try:
        units = json.loads(p.read_text(encoding="utf-8"))["files"][rel]["units"]
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return {u["title"] for u in units if u.get("split")}


def _strip_code(text: str) -> str:
    """코드 블록 안의 글자를 공백으로 바꾼다(위치는 유지). 코드 속 `[[...]]` 는 링크가 아니다."""
    out: list[str] = []
    in_fence = False
    for line in text.splitlines(keepends=True):
        if re.match(r"^\s*(```|~~~)", line):
            in_fence = not in_fence
            out.append(line)
        else:
            out.append(re.sub(r"[^\n]", " ", line) if in_fence else line)
    return "".join(out)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def format_report(result: dict[str, Any], limit: int = 30) -> str:
    """점검 결과를 사람이 읽을 글로 만든다. 같은 종류가 많으면 앞의 `limit` 개만 보인다."""
    st = result["stats"]
    lines = [f"점검: 문서 {st['files']}개 · 섹션 {st['sections']}개(규칙 ID 있음 {st['with_id']} / 없음 {st['without_id']})"]
    if st.get("speculations") or st.get("stale_pages"):
        s = get_settings()
        lines.append(f"위키 표기: 추측 {st.get('speculations', 0)}건(KNOWLEDGE_SPECULATION={s.knowledge_speculation}) · "
                     f"stale 문서 {st.get('stale_pages', 0)}개(KNOWLEDGE_STALE={s.knowledge_stale})")
    for level, label in (("errors", "오류"), ("warnings", "경고")):
        items = result[level]
        if not items:
            continue
        lines.append(f"\n{label} {len(items)}건")
        for it in items[:limit]:
            where = f"{it['path']}:{it['line']}" if it["line"] else it["path"]
            lines.append(f"  - [{it['code']}] {where} — {it['message']}")
        if len(items) > limit:
            lines.append(f"  … 외 {len(items) - limit}건")
    if not result["errors"] and not result["warnings"]:
        lines.append("문제 없음")
    return "\n".join(lines)

