"""설정 점검: 사내 환경으로 바꾼 뒤 한 번 실행해 항목별 OK/FAIL 을 본다.

실행: `python -m src.ops.doctor [--repo <repo_url> --sha <40자리 head_sha>] [--skip-models]`
확인 항목: 설정 요약(비밀 값은 가림) · 지식 문서 · LLM 호출 · 도구 호출 지원 · 구조화 출력 지원 · 임베딩 · git 접근 · 로그·보관 폴더.
사내 모델이 도구 호출·구조화 출력을 지원하지 않으면 이 서비스는 동작하지 않으므로 리뷰를 돌리기 전에 여기서 걸러 낸다.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field

from src.core.settings import Settings, get_settings

OK, FAIL, SKIP = "OK  ", "FAIL", "SKIP"


class _Probe(BaseModel):
    """구조화 출력 시험용 스키마."""

    answer: int = Field(description="두 수의 합")


def _mask(value: str) -> str:
    return "(설정 안 됨)" if not value else f"(설정됨, {len(value)}자)"  # 앞글자도 보이지 않게 한다


def summary(s: Settings) -> list[str]:
    """설정 요약. 키·토큰은 가린다."""
    return [
        f"LLM       : {s.llm_provider} / {s.model_id} / 엔드포인트 {s.llm_endpoint_url or '(기본)'} / 키 {_mask(s.llm_api_key)}",
        f"임베딩    : {s.embed_provider} / {s.embed_model_id} / 엔드포인트 {s.embed_endpoint_url or '(기본)'}",
        f"git       : 허용 호스트 {', '.join(s.git_allowed_hosts)} / 인증 {s.git_auth_mode} / 토큰 {_mask(s.github_read_token)}"
        + (f" / 로컬 경로 {s.repo_local_path}" if s.repo_local_path else ""),
        f"지식 문서 : {s.knowledge_dir}",
        f"인증서    : CA {s.tls_ca_bundle or '(기본)'} / 검증 {'켜짐' if s.tls_verify else '꺼짐(비권장)'}",
        f"로그·보관 : 로그 {'켜짐' if s.access_log_enabled else '꺼짐'} {s.log_dir} / 보관 {'켜짐' if s.review_archive else '꺼짐'} {s.review_archive_dir}",
    ]


def check_knowledge(s: Settings) -> tuple[bool, str]:
    from src.retriever import load_chunks

    root = Path(s.knowledge_dir)
    if not root.is_dir():
        return False, f"지식 문서 폴더가 없습니다: {root}"
    chunks = load_chunks(root, s.knowledge_rule_prefixes)
    if not chunks:
        return False, f"`{root}` 에 `## 제목` 으로 나뉜 *.md 문서가 없어 검색할 내용이 없습니다."
    return True, f"{len(chunks)}개 청크 ({len({c.metadata['source'] for c in chunks})}개 파일)"


def check_llm(s: Settings) -> tuple[bool, str]:
    from src.core.llm import get_llm, get_text

    out = get_llm(s).invoke("한 단어로만 답하세요: 안녕")
    text = get_text(out.content).strip()
    return bool(text), f"응답 {text[:40]!r}"


def check_tools(s: Settings) -> tuple[bool, str]:
    from langchain_core.tools import tool

    from src.core.llm import get_llm

    @tool
    def add(a: int, b: int) -> int:
        """두 수를 더한다."""
        return a + b

    res = get_llm(s).bind_tools([add]).invoke("도구를 사용해서 17 과 25 를 더하세요.")
    calls = getattr(res, "tool_calls", None) or []
    if not calls:
        return False, "모델이 도구 호출을 하지 않았습니다. 이 서비스는 도구 호출(function calling)을 지원하는 모델이 필요합니다."
    return True, f"도구 호출 {calls[0].get('name')}({calls[0].get('args')})"


def check_structured(s: Settings) -> tuple[bool, str]:
    from src.core.llm import get_llm

    out = get_llm(s).with_structured_output(_Probe).invoke("17 더하기 25 는 얼마인지 answer 에 숫자로 넣으세요.")
    if not isinstance(out, _Probe):
        return False, f"구조화 출력이 스키마 객체가 아닙니다({type(out).__name__})."
    return True, f"answer={out.answer}"


def check_embedding(s: Settings) -> tuple[bool, str]:
    from src.core.llm import get_embeddings

    vec = get_embeddings(s).embed_query("연차 신청 결재")
    return len(vec) > 0, f"{len(vec)}차원"


def check_git(s: Settings, repo: str, sha: str) -> tuple[bool, str]:
    from src.core.schemas import ParsedRequest
    from src.code_source.workspace import WorkspaceError, prepare_workspace

    try:
        with prepare_workspace(ParsedRequest(repo_url=repo, head_sha=sha, diff=""), s) as ws:
            n = sum(1 for p in ws.root.rglob("*") if p.is_file())
        return True, f"{ws.source} 에서 {sha[:12]} 를 가져와 파일 {n}개를 확인했습니다."
    except WorkspaceError as e:
        return False, f"{e.message} {e.detail}".strip()


def check_dirs(s: Settings) -> tuple[bool, str]:
    problems = []
    for label, path in (("로그", s.log_dir), ("보관", s.review_archive_dir)):
        p = Path(path)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            problems.append(f"{label} 폴더를 만들 수 없습니다({p}): {type(e).__name__}")
            continue
        if not os.access(p, os.W_OK):
            problems.append(f"{label} 폴더에 쓸 수 없습니다: {p}")
    return not problems, "; ".join(problems) or "쓸 수 있음"


def run(s: Settings, repo: str = "", sha: str = "", skip_models: bool = False, out: Callable[[str], None] = print) -> int:
    """점검을 돌려 결과를 출력하고 실패 개수를 돌려준다."""
    out("설정")
    for line in summary(s):
        out("  " + line)
    out("")
    checks: list[tuple[str, Callable[[], tuple[bool, str]] | None]] = [
        ("지식 문서", lambda: check_knowledge(s)),
        ("로그·보관 폴더", lambda: check_dirs(s)),
        ("LLM 호출", None if skip_models else (lambda: check_llm(s))),
        ("도구 호출 지원", None if skip_models else (lambda: check_tools(s))),
        ("구조화 출력 지원", None if skip_models else (lambda: check_structured(s))),
        ("임베딩", None if skip_models else (lambda: check_embedding(s))),
        ("git 접근", (lambda: check_git(s, repo, sha)) if repo and sha else None),
    ]
    failed = 0
    for name, fn in checks:
        if fn is None:
            out(f"[{SKIP}] {name}")
            continue
        try:
            ok, msg = fn()
        except Exception as e:  # noqa: BLE001 - 점검은 예외 대신 원인을 보여 준다
            ok, msg = False, f"{type(e).__name__}: {str(e)[:200]}"
        failed += 0 if ok else 1
        out(f"[{OK if ok else FAIL}] {name}: {msg}")
    out("")
    out("모든 점검 통과" if not failed else f"실패 {failed}건. 위 FAIL 항목의 설정(.env)을 고친 뒤 다시 실행하세요.")
    return failed


def main() -> None:
    ap = argparse.ArgumentParser(description="설정 점검")
    ap.add_argument("--repo", default="", help="git 접근을 시험할 repo_url")
    ap.add_argument("--sha", default="", help="git 접근을 시험할 40자리 head_sha")
    ap.add_argument("--skip-models", action="store_true", help="모델 호출(LLM·임베딩) 점검을 건너뜀")
    args = ap.parse_args()
    sys.exit(1 if run(get_settings(), args.repo, args.sha, args.skip_models) else 0)


if __name__ == "__main__":
    main()
