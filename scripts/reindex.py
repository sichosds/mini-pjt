"""지식 문서(사내 위키 .md)를 RAG 에 최신으로 반영한다. 서버를 재시작하지 않아도 된다.

- 서버가 떠 있으면: 서버에 갱신을 요청한다(같은 PC 에서만 가능). 바뀐 조각만 임베딩하고 검색기를 바꿔 끼운다.
- 서버가 꺼져 있으면: 직접 벡터DB 에 적재한다. 서버는 다음에 켤 때 그 결과를 쓴다.

클릭 한 번: Windows 는 scripts\\reindex.bat, Linux·macOS 는 scripts/reindex.sh.
직접 실행: python scripts/reindex.py [--url http://127.0.0.1:8000] [--direct]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_URL = os.environ.get("REINDEX_URL", "http://127.0.0.1:8000")
# 서버는 같은 PC 에 있다. 사내 프록시 환경 변수(HTTP_PROXY)를 따르면 요청이 프록시로 가서 서버를 못 찾거나
# 프록시가 붙인 X-Forwarded-For 때문에 403 이 나므로, 프록시 없이 직접 연결한다.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def server_is_up(url: str) -> bool:
    """서버의 /health 에 응답하는지 확인한다."""
    try:
        with _OPENER.open(f"{url}/health", timeout=3) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _admin_key_from_env_file() -> str:
    """프로젝트 `.env` 의 ADMIN_KEY 를 읽는다(서버와 같은 설정을 쓰므로 따로 입력할 필요가 없다)."""
    try:
        from src.core.settings import get_settings

        return get_settings().admin_key
    except Exception:  # noqa: BLE001 - 설정을 못 읽으면 키 없이 요청한다(서버가 키를 요구하면 403 안내가 나온다)
        return ""


def ask_server(url: str) -> dict:
    """실행 중인 서버에 갱신을 요청하고 결과를 돌려준다. 임베딩이 오래 걸릴 수 있어 대기 한도를 길게 둔다."""
    req = urllib.request.Request(f"{url}/admin/reindex", data=b"", method="POST")
    key = os.environ.get("ADMIN_KEY") or _admin_key_from_env_file()
    if key:
        req.add_header("X-Admin-Key", key)
    try:
        with _OPENER.open(req, timeout=1800) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except (ValueError, OSError):
            body = {}
        return {"ok": False, "error": body.get("error") or f"서버가 {e.code} 로 응답했습니다"}
    except (urllib.error.URLError, OSError, ValueError) as e:  # 대기 한도 초과·연결 끊김: 서버 쪽 갱신은 계속될 수 있다
        return {"ok": False, "error": f"서버 응답을 받지 못했습니다({type(e).__name__}). 서버 로그를 확인하고 잠시 뒤 다시 실행해 주세요"}


def run_direct() -> dict:
    """서버 없이 직접 적재한다(서버가 꺼져 있을 때)."""
    from src.retriever import knowledge_report, sync_knowledge

    result = sync_knowledge()
    report = knowledge_report()
    return {"ok": True, **result, "files": report["files"], "skipped_files": report["skipped_files"],
            "empty_files": report["empty_files"], "renumbered_titles": report["renumbered_titles"]}


def show(result: dict, via: str) -> int:
    """결과를 읽기 쉽게 출력하고 종료 코드를 돌려준다."""
    if not result.get("ok"):
        print(f"실패: {result.get('error', '알 수 없는 오류')}")
        return 1
    labels = {"full": "처음 적재(전체)", "incremental": "바뀐 부분만 반영", "unchanged": "바뀐 문서 없음"}
    print(f"[{via}] {labels.get(result['mode'], result['mode'])}")
    skipped = result.get("skipped_files", 0)
    print(f"  문서 파일 {result['files']}개 / 조각 {result['chunks']}개" + (f" (index.md·log.md 등 제외 {skipped}개)" if skipped else ""))
    print(f"  새로 {result['added']} · 수정 {result['updated']} · 삭제 {result['removed']} · 그대로 {result['unchanged']}")
    if result.get("seconds") is not None:
        print(f"  걸린 시간 {result['seconds']}초")
    if result.get("empty_files"):
        print(f"\n주의: 조각이 하나도 안 나온 파일 {len(result['empty_files'])}개 (내용이 비었거나 UTF-8 이 아닌 문서입니다)")
        for name in result["empty_files"][:20]:
            print(f"   - {name}")
    if result.get("renumbered_titles"):
        print(f"\n참고: 같은 파일 안에 제목이 겹쳐 번호를 붙인 조각 {len(result['renumbered_titles'])}개")
    return 0


def prepare(args: argparse.Namespace) -> int | None:
    """적재 전 단계: (설정돼 있으면) 규칙 ID 자동 부여 → 지식 문서 점검 → (`--dry-run` 이면) 미리보기.

    적재를 계속하면 None, 여기서 끝내야 하면 종료 코드를 돌려준다.
    """
    try:
        from src.core.settings import get_settings
        from src.ops.knowledge_lint import format_report, lint_knowledge

        s = get_settings()
    except Exception as e:  # noqa: BLE001 - 설정을 못 읽으면 기존 동작(적재)으로 넘어간다
        print(f"점검을 건너뜁니다(설정을 읽지 못함: {type(e).__name__})")
        return None
    if s.knowledge_source_dir and not args.skip_ids:
        if args.dry_run:
            print(f"규칙 ID 부여 단계는 미리보기에서 건너뜁니다(원본 {s.knowledge_source_dir}). 미리 보려면 scripts/assign_rule_ids.py --dry-run")
        else:
            from src.ops.rule_ids import assign_rule_ids, format_summary

            print(f"규칙 ID 자동 부여: {s.knowledge_source_dir} → {s.knowledge_dir}")
            try:
                print(format_summary(assign_rule_ids(s.knowledge_source_dir, s.knowledge_dir, s)) + "\n")
            except ValueError as e:
                print(f"실패: {e}")
                return 1
            except Exception as e:  # noqa: BLE001 - 반쯤 정제된 상태로 적재하지 않는다
                print(f"규칙 ID 부여에 실패해 적재하지 않습니다({type(e).__name__}). `python -m src.ops.doctor` 로 LLM 설정을 점검하거나 --skip-ids 로 건너뛰세요")
                return 1
    result = lint_knowledge(Path(s.knowledge_dir), s)
    print(format_report(result, 15) + "\n")
    if result["errors"] and not args.force:
        print("점검 오류가 있어 적재하지 않습니다. 문서를 고치거나, 그래도 적재하려면 --force 를 주세요")
        return 1
    if args.dry_run:
        from scripts.lint_knowledge import describe_preview
        from src.retriever import preview_sync

        print(describe_preview(preview_sync(s)))
        return 0
    return None


def main() -> int:
    """명령줄 진입점."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="지식 문서(RAG)를 최신으로 반영한다.")
    ap.add_argument("--url", default=DEFAULT_URL, help="서버 주소(기본 http://127.0.0.1:8000)")
    ap.add_argument("--direct", action="store_true", help="서버를 거치지 않고 직접 적재한다(서버가 꺼져 있을 때만)")
    ap.add_argument("--dry-run", action="store_true", help="점검과 '바뀔 조각 수' 미리보기만 하고 적재하지 않는다(임베딩·LLM 호출 없음)")
    ap.add_argument("--force", action="store_true", help="점검 오류(규칙 ID 중복 등)가 있어도 적재한다")
    ap.add_argument("--skip-ids", action="store_true", help="KNOWLEDGE_SOURCE_DIR 가 있어도 규칙 ID 자동 부여를 건너뛴다")
    args = ap.parse_args()
    url = args.url.rstrip("/")

    rc = prepare(args)
    if rc is not None:
        return rc

    if not args.direct and server_is_up(url):
        print(f"서버({url})에 지식 문서 갱신을 요청합니다. 문서가 많으면 시간이 걸립니다…")
        return show(ask_server(url), "서버 반영")
    if not args.direct:
        print(f"서버({url})가 꺼져 있어 직접 적재합니다. 서버는 다음에 켤 때 이 결과를 씁니다.")
    try:
        result = run_direct()
    except Exception as e:  # noqa: BLE001 - 자격 증명·임베딩 오류 등을 traceback 대신 안내로 보여 준다
        result = {"ok": False, "error": f"직접 적재하지 못했습니다({type(e).__name__}). `python -m src.ops.doctor` 로 임베딩 설정을 점검해 주세요"}
    return show(result, "직접 적재")


if __name__ == "__main__":
    sys.exit(main())
