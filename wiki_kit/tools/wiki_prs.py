"""마지막 반영 이후 merge 된 PR 목록과 영향 페이지 후보를 뽑는다(PR 반영 작업의 1단계). `gh` 를 쓴다.

- 기준 시각: `--since`(날짜 또는 ISO 시각)를 주지 않으면 log.md 의 마지막 `sync-pr` 줄의 `until <시각>`.
- PR 마다 바뀐 소스 파일과, 그 파일을 frontmatter `sources` 에 둔 페이지(영향 페이지 후보)를 보여 준다.
  어느 페이지에도 걸리지 않는 파일은 "위키에 없는 영역"으로 따로 보여 준다(새 페이지 후보).
- 마지막에 log.md 에 남길 `sync-pr` 줄을 제안한다(until = 가장 늦은 merge 시각).

실행(위키 루트에서): python .wiki-kit/wiki_prs.py [--since 2026-12-01] [--limit 50] [--json]
사내 GitHub Enterprise: config.json 의 gh_host, 먼저 `gh auth login --hostname <호스트>`.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wikikit_common import (  # noqa: E402
    DEFAULT_ROOT, LOG_LINE, gh, list_pages, load_config, parse_frontmatter, read_text, source_matches, utf8_console,
)


def last_sync(root: Path, cfg: Dict[str, Any]) -> str:
    """log.md 의 마지막 sync-pr 줄의 until 시각. 없으면 빈 문자열."""
    p = root / cfg["log_file"]
    if not p.exists():
        return ""
    found = ""
    for line in read_text(p).splitlines():
        m = LOG_LINE.match(line.rstrip())
        if m and m.group(2) == "sync-pr":
            u = re.search(r"\buntil (\d{4}-\d{2}-\d{2}T[\d:]+Z?)", m.group(3))
            if u:
                found = u.group(1)
    return found


def page_sources(root: Path, cfg: Dict[str, Any]) -> Dict[str, List[str]]:
    """페이지별 frontmatter sources."""
    out: Dict[str, List[str]] = {}
    for rel in list_pages(root, cfg):
        try:
            fm, _, _ = parse_frontmatter(read_text(root / rel))
        except (UnicodeDecodeError, OSError):
            continue
        src = (fm or {}).get("sources") or []
        out[rel] = src if isinstance(src, list) else [src]
    return out


def collect(root: Path, since: str, limit: int = 50) -> Dict[str, Any]:
    """since 이후 merge 된 PR 과 영향 페이지 후보를 모은다."""
    cfg = load_config(root)
    repo = cfg.get("source_repo") or ""
    if not repo:
        raise RuntimeError(".wiki-kit/config.json 에 source_repo(owner/name)를 설정해 주세요")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
        since += "T00:00:00Z"
    listed = json.loads(gh(["pr", "list", "-R", repo, "--state", "merged", "--search", f"merged:>{since}",
                            "--json", "number,title,mergedAt,url", "--limit", str(limit)], cfg) or "[]")
    prs = sorted((p for p in listed if (p.get("mergedAt") or "") > since), key=lambda p: p["mergedAt"])
    pages = page_sources(root, cfg)
    uncovered: Dict[str, List[int]] = {}
    for pr in prs:
        view = json.loads(gh(["pr", "view", str(pr["number"]), "-R", repo, "--json", "files"], cfg) or "{}")
        files = [f["path"] for f in view.get("files", [])]
        pr["files"] = files
        pr["pages"] = sorted(rel for rel, srcs in pages.items() if any(source_matches(f, srcs) for f in files))
        for f in files:
            if not any(source_matches(f, srcs) for srcs in pages.values()):
                uncovered.setdefault(f, []).append(pr["number"])
    until = prs[-1]["mergedAt"] if prs else since
    log_line = (f"## [{date.today().isoformat()}] sync-pr | {', '.join('#' + str(p['number']) for p in prs)} | until {until}"
                if prs else "")
    return {"since": since, "prs": prs, "uncovered": uncovered, "log_line": log_line, "limit_hit": len(listed) >= limit}


def format_text(r: Dict[str, Any]) -> str:
    """사람(과 에이전트)이 읽을 결과."""
    if not r["prs"]:
        return f"{r['since']} 이후 merge 된 PR 이 없습니다. 반영할 것이 없으면 log.md 를 고치지 마세요."
    lines = [f"{r['since']} 이후 merge 된 PR {len(r['prs'])}개"]
    if r["limit_hit"]:
        lines.append("주의: 조회 상한에 걸렸습니다. --limit 를 늘리거나 --since 를 좁혀 다시 실행하세요")
    for pr in r["prs"]:
        lines.append(f"\n#{pr['number']} {pr['title']} (merge {pr['mergedAt']})")
        files = pr["files"]
        lines.append(f"  바뀐 파일 {len(files)}개: " + ", ".join(files[:15]) + (" …" if len(files) > 15 else ""))
        lines.append("  영향 페이지 후보: " + (", ".join(pr["pages"]) if pr["pages"] else "(없음)"))
    if r["uncovered"]:
        lines.append(f"\n위키에 없는 영역(어느 페이지의 sources 에도 없음) {len(r['uncovered'])}개 — 새 페이지가 필요한지 판단하세요:")
        for f, nums in list(r["uncovered"].items())[:30]:
            lines.append(f"  {f} (PR {', '.join('#' + str(n) for n in nums)})")
    lines.append(f"\n반영을 마치면 {('log.md')} 끝에 이 줄을 추가하세요:\n{r['log_line']}")
    return "\n".join(lines)


def main() -> int:
    """명령줄 진입점."""
    utf8_console()
    ap = argparse.ArgumentParser(description="merge 된 PR 과 영향 페이지 후보")
    ap.add_argument("--since", default="", help="이 시각 이후 merge 된 PR(YYYY-MM-DD 또는 ISO 시각). 기본: log.md 의 마지막 sync-pr")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--json", action="store_true", help="JSON 으로 출력")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    args = ap.parse_args()
    root = Path(args.root).resolve()
    since = args.since or last_sync(root, load_config(root))
    if not since:
        print("log.md 에 sync-pr 기록이 없습니다. 처음에는 --since YYYY-MM-DD 로 기준 날짜를 주세요")
        return 2
    try:
        r = collect(root, since, args.limit)
    except RuntimeError as e:
        print(f"실패: {e}")
        return 1
    print(json.dumps(r, ensure_ascii=False, indent=1) if args.json else format_text(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
