"""추측 현황판: 페이지별 `> [!추측]` 건수·나이(언제부터 남았는지)와 status 를 표로 보여 준다. 모델을 부르지 않는다.

- 나이는 위키 레포의 `git blame` 으로 그 줄이 마지막으로 바뀐 날짜에서 센다(아직 커밋하지 않은 줄은 오늘).
- 오래된 추측이 많은 페이지부터 보여 주므로 "추측 검증" 요청(규약 3-2)의 순서를 정할 때 쓴다.
- status 가 stale 인 페이지, draft 로 오래 남은 페이지도 함께 센다.

실행(위키 루트에서): python .wiki-kit/wiki_speculation.py [--detail] [--older-than 30] [--json] [--html [파일]] [--open]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wikikit_html as H  # noqa: E402
from wikikit_common import (  # noqa: E402
    DEFAULT_ROOT, FENCE, SPECULATION, git, list_pages, load_config, parse_frontmatter, read_text, utf8_console,
)

_AUTHOR_TIME = re.compile(r"^author-time (\d+)$")
_HEADER = re.compile(r"^[0-9a-f]{40} \d+ (\d+)")


def blame_dates(root: Path, rel: str) -> Dict[int, date]:
    """줄 번호(1부터) → 그 줄이 마지막으로 바뀐 날짜. git 레포가 아니거나 실패하면 빈 dict."""
    out = git(["blame", "--line-porcelain", "--", rel], root, check=False, timeout=30)
    dates: Dict[int, date] = {}
    line_no: Optional[int] = None
    for line in out.splitlines():
        h = _HEADER.match(line)
        if h:
            line_no = int(h.group(1))
            continue
        m = _AUTHOR_TIME.match(line)
        if m and line_no is not None:
            dates[line_no] = datetime.fromtimestamp(int(m.group(1))).date()
    return dates


def speculations(text: str) -> List[Dict[str, Any]]:
    """페이지 안의 추측 줄: [{"line", "section", "text"}]. 코드 블록 안은 세지 않는다."""
    out: List[Dict[str, Any]] = []
    section = ""
    in_fence = False
    for i, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("## "):
            section = line[3:].strip()
        elif SPECULATION.match(line):
            body = re.sub(r"^\s*>\s*\[!추측\]\s*", "", line).strip()
            out.append({"line": i, "section": section, "text": body})
    return out


def board(root: Path, today: Optional[date] = None) -> Dict[str, Any]:
    """현황 계산. 반환: pages(추측 있는 페이지, 오래된 순)·totals."""
    cfg = load_config(root)
    today = today or date.today()
    pages: List[Dict[str, Any]] = []
    status_count: Dict[str, int] = {}
    for rel in list_pages(root, cfg):
        try:
            text = read_text(root / rel)
        except (UnicodeDecodeError, OSError):
            continue
        fm, _, _ = parse_frontmatter(text)
        status = str((fm or {}).get("status") or "(없음)")
        status_count[status] = status_count.get(status, 0) + 1
        specs = speculations(text)
        if not specs and status != "stale":
            continue
        dates = blame_dates(root, rel) if specs else {}
        for s in specs:
            d = dates.get(s["line"], today)
            s["since"] = d.isoformat()
            s["age_days"] = (today - d).days
        pages.append({
            "page": rel, "title": str((fm or {}).get("title") or ""), "status": status, "updated": str((fm or {}).get("updated") or ""),
            "count": len(specs), "oldest_days": max([s["age_days"] for s in specs] + [0]), "items": specs,
        })
    pages.sort(key=lambda p: (-p["oldest_days"], -p["count"], p["page"]))
    ages = [s["age_days"] for p in pages for s in p["items"]]
    return {
        "today": today.isoformat(), "pages": pages,
        "totals": {"speculations": len(ages), "pages_with": sum(1 for p in pages if p["count"]),
                   "over_30d": sum(1 for a in ages if a > 30), "over_90d": sum(1 for a in ages if a > 90),
                   "status": status_count, "pages": sum(status_count.values())},
    }


def format_text(r: Dict[str, Any], detail: bool = False, older_than: int = 0) -> str:
    """사람이 읽는 출력."""
    t = r["totals"]
    st = ", ".join(f"{k} {v}" for k, v in sorted(t["status"].items()))
    lines = [f"추측 현황({r['today']}): 추측 {t['speculations']}건 · 페이지 {t['pages_with']}개 · 30일 넘음 {t['over_30d']}건 · 90일 넘음 {t['over_90d']}건",
             f"페이지 status: {st or '없음'} (전체 {t['pages']}개)", ""]
    rows = [p for p in r["pages"] if p["oldest_days"] >= older_than or (p["status"] == "stale" and not older_than)]
    if not rows:
        return "\n".join(lines + ["해당하는 페이지가 없습니다."])
    width = max(len(p["page"]) for p in rows)
    lines.append(f"  {'페이지'.ljust(width)}  status    추측  가장 오래됨")
    for p in rows:
        oldest = f"{p['oldest_days']}일" if p["count"] else "-"
        lines.append(f"  {p['page'].ljust(width)}  {p['status'][:8].ljust(8)}  {str(p['count']).rjust(4)}  {oldest}")
        if detail:
            for s in sorted(p["items"], key=lambda s: -s["age_days"]):
                if s["age_days"] >= older_than:
                    lines.append(f"      {p['page']}:{s['line']} [{s['section'] or '-'}] {s['age_days']}일 · {s['text'][:70]}")
    lines += ["", "오래된 페이지부터 \"<페이지> 의 추측을 소스코드로 확인해 줘\" 로 시키세요(규약 3-2). stale 페이지도 같은 절차입니다."]
    return "\n".join(lines)


def to_html(r: Dict[str, Any], root_name: str = "", older_than: int = 0) -> str:
    """HTML 리포트(파일 하나, 외부 자원 없음). 페이지 표와 추측 줄 전체 목록."""
    t = r["totals"]
    stale = t["status"].get("stale", 0)
    body = H.stats([(t["speculations"], "추측 줄"), (t["pages_with"], "추측이 있는 페이지"), (t["over_30d"], "30일 넘은 추측"),
                    (t["over_90d"], "90일 넘은 추측"), (stale, "stale 페이지"), (t["pages"], "전체 페이지")])
    status = " ".join(H.status_badge(k) + f' <span class="muted">{H.e(v)}</span>' for k, v in sorted(t["status"].items()))
    body += H.card("페이지 status 분포", f"<p>{status or '없음'}</p>",
                   desc="verified = 코드와 대조함, draft = 아직 대조 전, stale = 대조 이후 코드가 바뀜")
    pages = [p for p in r["pages"] if p["oldest_days"] >= older_than or (p["status"] == "stale" and not older_than)]
    rows = [[f'<span class="mono">{H.e(p["page"])}</span>', H.e(p["title"]), H.status_badge(p["status"]), H.e(p["count"]),
             H.age_badge(p["oldest_days"]) if p["count"] else '<span class="muted">-</span>', H.e(p["updated"] or "-")] for p in pages]
    body += H.card("검증할 페이지(오래된 순)",
                   H.table(["페이지", "제목", "status", "추측", "가장 오래됨", "updated"], rows, numeric=(3, 4))
                   if rows else '<p class="empty">해당하는 페이지가 없습니다</p>', right=f"{len(rows)}개",
                   desc='맨 위부터 "<페이지> 의 추측을 소스코드로 확인해 줘" 로 시키세요(규약 3-2). stale 페이지도 같은 절차입니다.')
    items = sorted(((p["page"], s) for p in pages for s in p["items"] if s["age_days"] >= older_than),
                   key=lambda x: (-x[1]["age_days"], x[0], x[1]["line"]))
    irows = [[f'<span class="mono">{H.e(pg)}:{H.e(s["line"])}</span>', H.e(s["section"] or "-"), H.age_badge(s["age_days"]),
              H.e(s["since"]), H.e(s["text"])] for pg, s in items]
    body += H.card("추측 줄 전체", H.table(["위치", "섹션", "나이", "남긴 날", "내용"], irows, numeric=(2,)) if irows else '<p class="empty">없음</p>',
                   right=f"{len(irows)}건", desc="나이는 위키 레포 git blame 의 그 줄 날짜부터 셉니다(커밋 전이면 0일).")
    sub = f"{root_name} · {r['today']} 기준" + (f" · {older_than}일 이상만" if older_than else "")
    return H.page("추측 현황", sub, body, "wiki_speculation.py")


def main() -> int:
    """명령줄 진입점."""
    utf8_console()
    ap = argparse.ArgumentParser(description="페이지별 추측 건수·나이 현황")
    ap.add_argument("--detail", action="store_true", help="추측 줄마다 위치·나이·내용을 보인다")
    ap.add_argument("--older-than", type=int, default=0, help="이 일수 이상 된 추측만")
    ap.add_argument("--json", action="store_true", help="JSON 으로 출력")
    ap.add_argument("--html", nargs="?", const="", default=None, metavar="파일",
                    help="HTML 리포트로 저장(파일을 안 주면 .wiki-kit/reports/speculation.html)")
    ap.add_argument("--open", action="store_true", help="HTML 저장 후 브라우저로 연다")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    args = ap.parse_args()
    root = Path(args.root).resolve()
    r = board(root)
    if args.html is not None or args.open:
        path = H.write_report(root, "speculation", to_html(r, root.name, max(0, args.older_than)), args.html or None, args.open)
        print(f"HTML 리포트: {path}")
        return 0
    print(json.dumps(r, ensure_ascii=False, indent=1) if args.json else format_text(r, args.detail, max(0, args.older_than)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
