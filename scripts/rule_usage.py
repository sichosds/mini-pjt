"""규칙 사용 현황(관리자용): 리뷰 에이전트가 실제로 인용한 지식 규칙 ID 를 센다. 웹 경로 없이 서버 PC 에서 실행한다.

많이 인용된 규칙(너무 넓은 규칙일 수 있음), 한 번도 인용되지 않은 규칙(죽었거나 검색으로 닿지 않는 규칙),
지식에 없는 ID(지어낸 인용이거나 바뀐 번호)를 보여 줘 어떤 지식 문서를 손볼지 고르게 돕는다. 보관 파일·평가 결과는 읽기만 한다.

실행: python scripts/rule_usage.py                                  보관 .md 전체(REVIEW_ARCHIVE_DIR)
      python scripts/rule_usage.py --days 30 --top 20               최근 30일, 상위 20개
      python scripts/rule_usage.py --from 2026-12-01 --to 2026-12-11
      python scripts/rule_usage.py --eval-results evaluation/results/round2_a.json   평가 결과도 함께(파일 또는 폴더, 여러 번 가능)
      python scripts/rule_usage.py --eval-results evaluation/results/round2_a.json --no-archive   평가 결과만
      --json                                                        JSON 으로 출력
      --csv 경로.csv                                                규칙별 표(UTF-8 BOM, Excel 용. frontend/ 안은 거부)
      --archive-dir 폴더 / --knowledge-dir 폴더                     설정 대신 이 폴더를 읽는다
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"날짜는 YYYY-MM-DD 형식이어야 합니다: {text}")


def main(argv: list[str] | None = None) -> int:
    """명령줄 진입점."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="규칙 사용 현황(인용된 규칙 ID 집계)")
    ap.add_argument("--from", dest="start", type=_day, help="시작 날짜(포함, 보관 파일 이름의 날짜 기준)")
    ap.add_argument("--to", dest="end", type=_day, help="끝 날짜(포함)")
    ap.add_argument("--days", type=int, help="--from 이 없을 때 끝 날짜(기본 오늘)부터 거슬러 올라갈 일수. 날짜를 하나도 주지 않으면 전체")
    ap.add_argument("--archive-dir", type=Path, help="리뷰 보관 폴더(기본 설정의 REVIEW_ARCHIVE_DIR)")
    ap.add_argument("--no-archive", action="store_true", help="보관 파일을 읽지 않는다(평가 결과만 볼 때)")
    ap.add_argument("--eval-results", type=Path, action="append", default=[], help="평가 결과 JSON 파일 또는 폴더(여러 번 쓸 수 있다)")
    ap.add_argument("--knowledge-dir", type=Path, help="지식 폴더(기본 설정의 KNOWLEDGE_DIR)")
    ap.add_argument("--top", type=int, default=10, help="많이 인용된 규칙을 몇 개 보일지(기본 10)")
    ap.add_argument("--json", action="store_true", help="JSON 으로 출력한다")
    ap.add_argument("--csv", type=Path, help="규칙별 표를 이 .csv 로 저장한다")
    args = ap.parse_args(argv)
    end, start = args.end, args.start
    if args.days is not None and start is None:
        end = end or date.today()
        start = end - timedelta(days=max(1, args.days) - 1)

    from src.ops.rule_usage import build_usage, check_csv_output, render_text, write_csv

    try:
        if args.csv:
            check_csv_output(args.csv)
        report = build_usage(args.archive_dir, start, end, args.eval_results, args.knowledge_dir, use_archive=not args.no_archive)
    except ValueError as e:
        print(f"실패: {e}")
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(render_text(report, max(1, args.top)))
        if not report["totals"]["archive_files"] and not report["totals"]["eval_files"]:
            print("\n주의: 읽은 답변이 없습니다(REVIEW_ARCHIVE·REVIEW_ARCHIVE_DIR 또는 --eval-results 를 확인하세요)")
    if args.csv:
        path = write_csv(report, args.csv)
        print(f"CSV: {path}", file=sys.stderr if args.json else sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
