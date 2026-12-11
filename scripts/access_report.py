"""접속 로그 리포트 만들기(관리자용): `LOG_DIR/access-*.jsonl` 을 집계해 로컬 HTML 파일 하나로 만든다.

웹 서버에 경로를 추가하지 않는다. 서버 PC 에서 실행하고 결과 파일을 브라우저로 연다. 로그는 읽기만 한다.
기본 리포트는 집계만 담는다(IP·메일·이름 없음).

실행: python scripts/access_report.py                         최근 7일
      python scripts/access_report.py --from 2026-12-01 --to 2026-12-11 --open
      python scripts/access_report.py --days 30 --by-user       사용자별 표 추가(메일·IP 가림)
      python scripts/access_report.py --by-user --raw-identity  가리지 않은 원문(취급 주의)
      --reviews 500                                             리뷰 목록 건수(기본 300, 각 줄에 보관 .md 열기 링크)
      --out 경로.html                                           저장 위치(기본 LOG_DIR/reports/, frontend/ 안은 거부)
"""
from __future__ import annotations

import argparse
import sys
import webbrowser
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"날짜는 YYYY-MM-DD 형식이어야 합니다: {text}")


def main() -> int:
    """명령줄 진입점."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="접속 로그 리포트(HTML) 만들기")
    ap.add_argument("--from", dest="start", type=_day, help="시작 날짜(포함)")
    ap.add_argument("--to", dest="end", type=_day, help="끝 날짜(포함, 기본 오늘)")
    ap.add_argument("--days", type=int, default=7, help="--from 이 없을 때 끝 날짜부터 거슬러 올라갈 일수(기본 7)")
    ap.add_argument("--out", type=Path, help="저장할 .html 경로")
    ap.add_argument("--by-user", action="store_true", help="사용자별 표를 넣는다(메일·이름·IP 는 가린 값)")
    ap.add_argument("--raw-identity", action="store_true", help="--by-user 표에 가리지 않은 원문을 쓴다(취급 주의)")
    ap.add_argument("--reviews", type=int, default=300, help="리뷰 목록에 보일 최근 건수(기본 300)")
    ap.add_argument("--open", action="store_true", help="만든 뒤 브라우저로 연다")
    args = ap.parse_args()
    if args.raw_identity and not args.by_user:
        print("--raw-identity 는 --by-user 와 함께 써야 합니다")
        return 2
    end = args.end or date.today()
    start = args.start or end - timedelta(days=max(1, args.days) - 1)

    from src.ops.access_report import build_report

    try:
        path, st, data = build_report(start, end, args.out, by_user=args.by_user, raw_identity=args.raw_identity,
                                     max_reviews=max(1, args.reviews))
    except ValueError as e:
        print(f"실패: {e}")
        return 1
    ev = st["events"]
    print(f"기간 {start} ~ {end} · 로그 파일 {len(data.files)}개 · 읽지 못한 줄 {data.bad}개")
    print(f"리뷰 {ev.get('query', 0)}건 · 후속 질문 {ev.get('followup', 0)}건 · 첫 화면 접속 {ev.get('visit', 0)}건 · 분당 제한 {ev.get('rate_limited', 0)}건")
    if not data.files:
        print("주의: 기간 안의 접속 로그 파일이 없습니다(ACCESS_LOG_ENABLED·LOG_DIR 를 확인하세요). 빈 리포트를 만들었습니다")
    if args.raw_identity:
        print("주의: 가리지 않은 메일·이름·IP 가 들어 있습니다. 파일 공유에 주의하세요")
    print(f"리포트: {path}")
    if args.open:
        webbrowser.open(path.as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
