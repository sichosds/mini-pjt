"""환경 변수 기반 설정. 비밀 값은 .env 에서만 읽고 코드에 적지 않는다."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent  # src/core/settings.py → 프로젝트 루트
DATA_DIR = ROOT / "data"
CHROMA_DIR = ROOT / "chroma_db"
FRONTEND_DIR = ROOT / "frontend"
WORKSPACE_ROOT = ROOT / ".workspaces"
BUNDLE_PATH = DATA_DIR / "leave-approval-api.bundle"
COLLECTION_NAME = "review_knowledge"


def _bool(value: Any, default: bool) -> bool:
    """`true/false/1/0/yes/no/on/off` 를 읽는다. 비었거나 알 수 없으면 기본값."""
    text = str(value if value is not None else "").strip().lower()
    if text in ("1", "true", "yes", "y", "on"):
        return True
    if text in ("0", "false", "no", "n", "off"):
        return False
    return default


def _csv(value: Any, default: tuple[str, ...]) -> tuple[str, ...]:
    """쉼표로 나눈 목록을 읽는다. 비었으면 기본값."""
    items = tuple(x.strip() for x in str(value or "").split(",") if x.strip())
    return items or default


def _choice(value: Any, allowed: tuple[str, ...], default: str) -> str:
    """정해진 값 중 하나. 비었거나 모르는 값이면 기본값."""
    v = str(value or "").strip().lower()
    return v if v in allowed else default


def resolve_path(value: str, default: Path) -> str:
    """경로 설정을 절대 경로 문자열로 만든다. 비면 기본값, 상대 경로는 프로젝트 루트 기준(cwd 에 의존하지 않는다)."""
    text = (value or "").strip()
    if not text:
        return str(default)
    p = Path(text).expanduser()
    return str(p if p.is_absolute() else (ROOT / p).resolve())


_env_cache: dict[str, Any] = {"mtime": None, "values": {}}


def live_env(name: str, default: str = "") -> str:
    """`.env` 를 파일 수정 시각으로 다시 읽어 서버 재시작 없이 바뀌는 값을 돌려준다(로그·보관 켜기/끄기용).

    우선순위: `.env` 파일 → 프로세스 환경 변수 → 기본값. 파일이 없으면 환경 변수만 본다.
    """
    from dotenv import dotenv_values

    env_path = ROOT / ".env"
    try:
        mtime = env_path.stat().st_mtime_ns
    except OSError:
        mtime = None
    if mtime != _env_cache["mtime"]:
        try:
            _env_cache["values"] = dict(dotenv_values(env_path)) if mtime is not None else {}
        except Exception:  # noqa: BLE001 - 읽기 실패 시 환경 변수로 대체
            _env_cache["values"] = {}
        _env_cache["mtime"] = mtime
    value = _env_cache["values"].get(name)
    if value is None or str(value).strip() == "":
        value = os.environ.get(name, "")
    return str(value).strip() or default


def _int(name: str, default: int) -> int:
    """정수 환경 변수를 읽는다. 비었거나 숫자가 아니면 기본값을 쓴다."""
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """서버 설정 묶음. 테스트에서는 값을 바꿔 새로 만들어 주입한다."""

    model_id: str
    embed_model_id: str
    region: str
    github_read_token: str  # 서버 .env 에만 둔다. 응답·trace·로그로 내보내지 않는다(정책 6).
    repo_local_path: str  # 비어 있으면 GitHub, 값이 있으면 로컬 폴더 또는 .bundle
    review_timeout_sec: int  # 60분 상한(정책 7)
    batch_max_files: int
    batch_max_chars: int
    batch_concurrency: int
    request_concurrency: int
    llm_concurrency: int
    keepalive_sec: int
    tool_call_limit: int
    # 후속 질문(SERVICE.md §3 2-2). 기본값을 두어 기존 Settings(...) 호출이 깨지지 않게 한다.
    review_ttl_sec: int = 7200
    review_store_max: int = 50
    followup_max_turns: int = 15
    followup_timeout_sec: int = 600
    followup_question_max: int = 2000
    followup_tool_limit: int = 12
    followup_block_limit: int = 5  # 차단된 질문(공격 시도)이 이만큼 쌓이면 그 리뷰의 후속 질문을 잠근다(정책 9)
    # ── 범용화(사내 환경 전환): 모두 기본값이 지금 동작(Bedrock·github.com·./data)이다 ──
    llm_provider: str = "bedrock"  # "bedrock" | "openai"(OpenAI 호환 API)
    llm_endpoint_url: str = ""  # 사내 LLM 엔드포인트. 비우면 공급자 기본 주소
    llm_api_key: str = ""
    llm_timeout_sec: int = 600
    embed_provider: str = "bedrock"  # "bedrock" | "openai"
    embed_endpoint_url: str = ""
    embed_api_key: str = ""
    tls_ca_bundle: str = ""  # 사내 인증서(CA) 파일. LLM·임베딩·git 공통
    tls_verify: bool = True
    git_allowed_hosts: tuple[str, ...] = ("github.com",)  # 서버 토큰을 보내도 되는 git 호스트(정책 6)
    git_allow_http: bool = False
    git_auth_mode: str = "basic"  # "basic" | "bearer" | "none"
    git_auth_user: str = "x-access-token"
    knowledge_dir: str = str(DATA_DIR)
    knowledge_source_dir: str = ""  # 규칙 ID 없는 원본 위키. 설정하면 reindex 가 먼저 ID 를 부여해 knowledge_dir(정제본)에 쓴다
    knowledge_rule_prefixes: tuple[str, ...] = ("coding_rules_", "api_conventions")
    knowledge_recursive: bool = True  # 하위 폴더까지 읽는다(위키는 폴더로 나뉜다)
    knowledge_exclude_files: tuple[str, ...] = ("readme.md", "index.md", "log.md", "claude.md", "agents.md")  # 지식이 아닌 파일(소문자 비교)
    knowledge_exclude_dirs: tuple[str, ...] = (".git", ".obsidian", ".trash", "node_modules", "raw", "assets")
    knowledge_include_intro: bool = False  # 첫 `##` 앞의 소개글도 조각으로 넣는다(`##` 가 하나도 없는 문서는 이 값과 무관하게 통째로 넣는다)
    knowledge_max_chars: int = 3000  # 한 조각의 최대 글자 수. 넘으면 `###`·문단 단위로 나눈다
    knowledge_speculation: str = "mark"  # 위키의 `> [!추측]` 줄: mark(미확인 표시를 붙여 적재) | drop(빼고 적재) | keep(그대로)
    knowledge_stale: str = "mark"  # frontmatter `status: stale` 문서: mark(조각마다 재확인 전 표시) | drop(적재 안 함) | keep(그대로)
    chroma_dir: str = str(CHROMA_DIR)
    workspace_dir: str = str(WORKSPACE_ROOT)
    access_log_enabled: bool = True
    log_dir: str = str(ROOT / "logs")
    trust_proxy_headers: bool = False
    review_archive: bool = True  # 검증 기간에는 true. 켜고 끄기는 .env 를 다시 읽어 재시작 없이 반영한다
    review_archive_dir: str = str(ROOT / "review_archive")
    review_archive_include_diff: bool = True
    review_archive_include_trace: bool = False
    # ── 남용 방지(보안 검토 반영) ──
    max_request_bytes: int = 10 * 1024 * 1024  # 요청 본문 상한(바이트). 넘으면 413
    rate_limit_query_per_min: int = 10  # 접속 IP 별 분당 리뷰 요청 수(0 이면 제한 없음)
    rate_limit_followup_per_min: int = 20  # 접속 IP 별 분당 후속 질문 수(0 이면 제한 없음)
    admin_key: str = ""  # 비우면 서버 PC(루프백) 제한만, 값이 있으면 X-Admin-Key 헤더도 맞아야 관리 엔드포인트가 열린다


def load_settings() -> Settings:
    """`.env` 를 읽어 Settings 를 새로 만든다."""
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
    env = os.environ.get
    return Settings(
        # 새 이름(LLM_MODEL 등)을 우선하고, 없으면 예전 이름을 읽는다.
        model_id=env("LLM_MODEL") or env("BEDROCK_MODEL_ID") or "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
        embed_model_id=env("EMBED_MODEL") or env("BEDROCK_EMBED_MODEL_ID") or "amazon.titan-embed-text-v2:0",
        region=env("LLM_REGION") or env("AWS_DEFAULT_REGION") or "us-east-1",
        github_read_token=(env("GIT_TOKEN") or env("GITHUB_READ_TOKEN") or "").strip(),
        repo_local_path=resolve_path(env("REPO_LOCAL_PATH") or "", Path("")) if (env("REPO_LOCAL_PATH") or "").strip() else "",
        review_timeout_sec=_int("REVIEW_TIMEOUT_SEC", 3600),
        batch_max_files=_int("BATCH_MAX_FILES", 6),
        batch_max_chars=_int("BATCH_MAX_CHARS", 20000),
        batch_concurrency=_int("BATCH_CONCURRENCY", 3),
        request_concurrency=_int("REQUEST_CONCURRENCY", 2),
        llm_concurrency=_int("LLM_CONCURRENCY", 6),
        keepalive_sec=_int("KEEPALIVE_SEC", 15),
        tool_call_limit=_int("TOOL_CALL_LIMIT", 25),
        review_ttl_sec=_int("REVIEW_TTL_SEC", 7200),
        review_store_max=_int("REVIEW_STORE_MAX", 50),
        followup_max_turns=_int("FOLLOWUP_MAX_TURNS", 15),
        followup_timeout_sec=_int("FOLLOWUP_TIMEOUT_SEC", 600),
        followup_question_max=_int("FOLLOWUP_QUESTION_MAX", 2000),
        followup_tool_limit=_int("FOLLOWUP_TOOL_LIMIT", 12),
        followup_block_limit=_int("FOLLOWUP_BLOCK_LIMIT", 5),
        llm_provider=(env("LLM_PROVIDER") or "bedrock").strip().lower(),
        llm_endpoint_url=(env("LLM_ENDPOINT_URL") or "").strip(),
        llm_api_key=(env("LLM_API_KEY") or "").strip(),
        llm_timeout_sec=_int("LLM_TIMEOUT_SEC", 600),
        embed_provider=(env("EMBED_PROVIDER") or "bedrock").strip().lower(),
        embed_endpoint_url=(env("EMBED_ENDPOINT_URL") or "").strip(),
        embed_api_key=(env("EMBED_API_KEY") or "").strip(),
        tls_ca_bundle=resolve_path(env("TLS_CA_BUNDLE") or "", Path("")) if (env("TLS_CA_BUNDLE") or "").strip() else "",
        tls_verify=_bool(env("TLS_VERIFY"), True),
        git_allowed_hosts=tuple(h.lower() for h in _csv(env("GIT_ALLOWED_HOSTS"), ("github.com",))),
        git_allow_http=_bool(env("GIT_ALLOW_HTTP"), False),
        git_auth_mode=(env("GIT_AUTH_MODE") or "basic").strip().lower(),
        git_auth_user=(env("GIT_AUTH_USER") or "x-access-token").strip(),
        knowledge_dir=resolve_path(env("KNOWLEDGE_DIR") or "", DATA_DIR),
        knowledge_source_dir=resolve_path(env("KNOWLEDGE_SOURCE_DIR") or "", Path("")) if (env("KNOWLEDGE_SOURCE_DIR") or "").strip() else "",
        knowledge_rule_prefixes=_csv(env("KNOWLEDGE_RULE_PREFIXES"), ("coding_rules_", "api_conventions")),
        knowledge_recursive=_bool(env("KNOWLEDGE_RECURSIVE"), True),
        knowledge_exclude_files=tuple(x.lower() for x in _csv(env("KNOWLEDGE_EXCLUDE_FILES"), ("readme.md", "index.md", "log.md", "claude.md", "agents.md"))),
        knowledge_exclude_dirs=tuple(x.lower() for x in _csv(env("KNOWLEDGE_EXCLUDE_DIRS"), (".git", ".obsidian", ".trash", "node_modules", "raw", "assets"))),
        knowledge_include_intro=_bool(env("KNOWLEDGE_INCLUDE_INTRO"), False),
        knowledge_max_chars=max(500, _int("KNOWLEDGE_MAX_CHARS", 3000)),
        knowledge_speculation=_choice(env("KNOWLEDGE_SPECULATION"), ("mark", "drop", "keep"), "mark"),
        knowledge_stale=_choice(env("KNOWLEDGE_STALE"), ("mark", "drop", "keep"), "mark"),
        chroma_dir=resolve_path(env("CHROMA_DIR") or "", CHROMA_DIR),
        workspace_dir=resolve_path(env("WORKSPACE_DIR") or "", WORKSPACE_ROOT),
        access_log_enabled=_bool(live_env("ACCESS_LOG_ENABLED"), True),
        log_dir=resolve_path(env("LOG_DIR") or "", ROOT / "logs"),
        trust_proxy_headers=_bool(env("TRUST_PROXY_HEADERS"), False),
        review_archive=_bool(live_env("REVIEW_ARCHIVE"), True),
        review_archive_dir=resolve_path(env("REVIEW_ARCHIVE_DIR") or "", ROOT / "review_archive"),
        review_archive_include_diff=_bool(env("REVIEW_ARCHIVE_INCLUDE_DIFF"), True),
        review_archive_include_trace=_bool(env("REVIEW_ARCHIVE_INCLUDE_TRACE"), False),
        max_request_bytes=max(1024, _int("MAX_REQUEST_BYTES", 10 * 1024 * 1024)),
        rate_limit_query_per_min=max(0, _int("RATE_LIMIT_QUERY_PER_MIN", 10)),
        rate_limit_followup_per_min=max(0, _int("RATE_LIMIT_FOLLOWUP_PER_MIN", 20)),
        admin_key=(env("ADMIN_KEY") or "").strip(),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """프로세스 안에서 한 번만 읽은 설정을 돌려준다."""
    return load_settings()
