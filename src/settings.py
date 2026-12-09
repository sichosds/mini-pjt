"""환경 변수 기반 설정. 비밀 값은 .env 에서만 읽고 코드에 적지 않는다."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CHROMA_DIR = ROOT / "chroma_db"
FRONTEND_DIR = ROOT / "frontend"
WORKSPACE_ROOT = ROOT / ".workspaces"
BUNDLE_PATH = DATA_DIR / "leave-approval-api.bundle"
COLLECTION_NAME = "review_knowledge"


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
    keepalive_sec: int
    tool_call_limit: int


def load_settings() -> Settings:
    """`.env` 를 읽어 Settings 를 새로 만든다."""
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
    return Settings(
        model_id=os.environ.get("BEDROCK_MODEL_ID") or "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
        embed_model_id=os.environ.get("BEDROCK_EMBED_MODEL_ID") or "amazon.titan-embed-text-v2:0",
        region=os.environ.get("AWS_DEFAULT_REGION") or "us-east-1",
        github_read_token=(os.environ.get("GITHUB_READ_TOKEN") or "").strip(),
        repo_local_path=(os.environ.get("REPO_LOCAL_PATH") or "").strip(),
        review_timeout_sec=_int("REVIEW_TIMEOUT_SEC", 3600),
        batch_max_files=_int("BATCH_MAX_FILES", 6),
        batch_max_chars=_int("BATCH_MAX_CHARS", 20000),
        batch_concurrency=_int("BATCH_CONCURRENCY", 3),
        request_concurrency=_int("REQUEST_CONCURRENCY", 2),
        keepalive_sec=_int("KEEPALIVE_SEC", 15),
        tool_call_limit=_int("TOOL_CALL_LIMIT", 25),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """프로세스 안에서 한 번만 읽은 설정을 돌려준다."""
    return load_settings()
