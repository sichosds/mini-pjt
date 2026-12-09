"""LLM·임베딩 생성과 응답 텍스트 추출. 모델은 함수 안에서 만든다(모듈 최상단 생성 금지)."""
from __future__ import annotations

from typing import Any

from src.settings import Settings, get_settings


def get_text(content: Any) -> str:
    """`ChatBedrockConverse` 응답 content(문자열 또는 블록 리스트)에서 텍스트만 뽑는다.

    텍스트 추출은 이 함수 한 곳에서만 한다. 도구 호출·추론 블록은 무시한다.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts)
    return str(content)


def get_llm(settings: Settings | None = None, **kwargs: Any):
    """Bedrock Claude 채팅 모델을 만든다. temperature 는 0 으로 고정한다(재현성)."""
    from botocore.config import Config
    from langchain_aws import ChatBedrockConverse

    s = settings or get_settings()
    kwargs.setdefault("temperature", 0)
    # 동시 묶음 리뷰에서 스로틀링(ThrottlingException)이 나면 적응형 재시도로 버틴다. 긴 응답을 위해 읽기 시간 제한도 늘린다.
    kwargs.setdefault("config", Config(retries={"max_attempts": 8, "mode": "adaptive"}, read_timeout=600))
    return ChatBedrockConverse(model=s.model_id, region_name=s.region, **kwargs)


def get_embeddings(settings: Settings | None = None):
    """Titan 임베딩(1024차원)을 만든다. 인자 이름이 LLM 과 달리 `model_id` 다."""
    from langchain_aws import BedrockEmbeddings

    s = settings or get_settings()
    return BedrockEmbeddings(model_id=s.embed_model_id, region_name=s.region)
