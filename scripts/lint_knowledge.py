"""지식 문서(사내 위키 .md) 점검기. 모델·임베딩을 부르지 않는다.

- 규칙 ID 중복·형식 오류, 규칙 ID 없는 섹션, 빈·너무 긴 섹션, 제목 중복, 깨진 `[[링크]]`, UTF-8 아닌 파일을 찾는다.
- `--dry-run`: 지금 reindex 를 돌리면 조각이 몇 개 새로·수정·삭제되는지 임베딩 없이 미리 센다(비용 확인용).

실행: python scripts/lint_knowledge.py [--dir <지식 폴더>] [--dry-run] [--limit 30]
종료 코드: 오류가 있으면 1, 없으면 0(경고만 있어도 0).
"""
from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def describe_preview(p: dict) -> str:
    """`preview_sync` 결과를 한 줄 안내로 만든다."""
    if p["mode"] == "full":
        return f"미리보기: 벡터DB 가 비어 있어 처음 적재합니다 — 조각 {p['chunks']}개를 모두 임베딩합니다"
    if p["mode"] == "unchanged":
        return f"미리보기: 바뀐 조각 없음(조각 {p['chunks']}개) — 임베딩 호출이 없습니다"
    return (f"미리보기: 새로 {p['added']} · 수정 {p['updated']} · 삭제 {p['removed']} · 그대로 {p['unchanged']}"
            f" — 임베딩 {p['added'] + p['updated']}건")


def main() -> int:
    """명령줄 진입점."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="지식 문서를 점검한다(모델 호출 없음).")
    ap.add_argument("--dir", default="", help="점검할 지식 폴더(기본: .env 의 KNOWLEDGE_DIR)")
    ap.add_argument("--dry-run", action="store_true", help="reindex 를 돌리면 바뀔 조각 수를 임베딩 없이 미리 센다")
    ap.add_argument("--limit", type=int, default=30, help="종류별로 보여 줄 최대 건수")
    args = ap.parse_args()

    from src.core.settings import get_settings
    from src.ops.knowledge_lint import format_report, lint_knowledge

    s = get_settings()
    if args.dir:
        s = dataclasses.replace(s, knowledge_dir=str(Path(args.dir).resolve()))
    print(f"지식 폴더: {s.knowledge_dir}")
    result = lint_knowledge(Path(s.knowledge_dir), s)
    print(format_report(result, args.limit))
    if args.dry_run:
        from src.retriever import preview_sync

        try:
            print("\n" + describe_preview(preview_sync(s)))
        except Exception as e:  # noqa: BLE001 - 벡터DB 를 못 읽어도 점검 결과는 보여 준다
            print(f"\n미리보기를 하지 못했습니다({type(e).__name__}). 벡터DB 폴더(CHROMA_DIR)를 확인해 주세요")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
