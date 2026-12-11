"""규칙 ID 자동 부여 실행기: ID 없는 사내 위키(.md)에 LLM 이 `CR-영역-번호`·`FD-영역-번호` 를 매겨 정제본 폴더에 쓴다.

사람 확인 없이 끝까지 돈다. 원본은 읽기만 하고, 본문은 바꾸지 않으며(제목 줄만), 한 번 준 ID 는 다시 돌려도 유지된다.
상세: `src/ops/rule_ids.py`, 사용법: `scripts/WIKI_INGEST.md` "규칙 ID 자동 부여".

실행: python scripts/assign_rule_ids.py [--src <원본 위키>] [--out <정제본 폴더>] [--no-llm] [--dry-run]
      기본값은 .env 의 KNOWLEDGE_SOURCE_DIR(원본) → KNOWLEDGE_DIR(정제본). 정제본을 만든 뒤 RAG 반영은 scripts/reindex
      (KNOWLEDGE_SOURCE_DIR 이 설정돼 있으면 reindex 가 이 단계를 먼저 자동으로 돈다).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    """명령줄 진입점."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="사내 위키에 규칙 ID 를 자동으로 부여한다.")
    ap.add_argument("--src", default="", help="원본 위키 폴더(기본: KNOWLEDGE_SOURCE_DIR)")
    ap.add_argument("--out", default="", help="정제본 폴더(기본: KNOWLEDGE_DIR)")
    ap.add_argument("--no-llm", action="store_true", help="LLM 없이 기본 규칙(파일 이름으로 영역 코드, 개요류 말고 모든 ## 에 부여)")
    ap.add_argument("--dry-run", action="store_true", help="무엇이 바뀔지만 보여 주고 아무것도 쓰지 않는다(LLM 은 부른다)")
    args = ap.parse_args()

    from src.core.settings import get_settings
    from src.ops.rule_ids import REPORT_NAME, assign_rule_ids, format_summary

    s = get_settings()
    src = args.src or s.knowledge_source_dir
    out = args.out or s.knowledge_dir
    if not src:
        print("원본 위키 폴더를 --src 로 주거나 .env 에 KNOWLEDGE_SOURCE_DIR 를 설정해 주세요")
        return 2
    print(f"원본: {Path(src).resolve()}\n정제본: {Path(out).resolve()}")
    try:
        r = assign_rule_ids(src, out, s, use_llm=not args.no_llm, dry_run=args.dry_run)
    except ValueError as e:
        print(f"실패: {e}")
        return 2
    except Exception as e:  # noqa: BLE001 - 모델 자격 증명 오류 등을 traceback 대신 안내로
        print(f"실패({type(e).__name__}). `python -m src.ops.doctor` 로 LLM 설정을 점검해 주세요")
        return 1
    print(format_summary(r))
    if not args.dry_run:
        print(f"\n섹션별 결과: {Path(out).resolve() / REPORT_NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
