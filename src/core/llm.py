"""LLM·임베딩 생성(Bedrock 기본, OpenAI 호환 API 로 교체 가능)과 응답 텍스트 추출. 모델은 함수 안에서 만든다(모듈 최상단 생성 금지)."""
from __future__ import annotations

import os
import threading
from typing import Any, Callable

from src.core.settings import Settings, get_settings

_gate: threading.BoundedSemaphore | None = None
_gate_lock = threading.Lock()


def get_llm_gate(settings: Settings | None = None) -> threading.BoundedSemaphore:
    """모델(Bedrock) 동시 호출 수를 프로세스 전체에서 제한하는 세마포어. 요청이 몇 개든 한도(`LLM_CONCURRENCY`)를 넘지 않는다."""
    global _gate
    with _gate_lock:
        if _gate is None:
            _gate = threading.BoundedSemaphore(max(1, (settings or get_settings()).llm_concurrency))
        return _gate


class StopRequested(Exception):
    """시간 상한·연결 끊김으로 에이전트 루프를 멈춘다(`stop_middleware`)."""


def stop_middleware(should_stop: Callable[[], bool]) -> Any:
    """모델을 부르기 직전마다 `should_stop()` 을 확인해 참이면 `StopRequested` 로 에이전트 루프를 끝내는 미들웨어.

    기다리는 쪽이 상한·연결 끊김으로 먼저 돌아가도 작업 스레드가 계속 모델을 부르며 동시 호출 자리를 쥐고 있지 않게 한다.
    이미 시작된 모델 호출 한 번은 중간에 끊지 못한다.
    """
    from langchain.agents.middleware import AgentMiddleware

    class StopWhen(AgentMiddleware):
        def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
            if should_stop():
                raise StopRequested
            return None

    return StopWhen()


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


def _http_verify(s: Settings) -> Any:
    """httpx 용 인증서 검증 설정. 사내 CA 파일이 있으면 그것으로, `TLS_VERIFY=false` 면 검증을 끈다(비권장)."""
    import ssl

    if s.tls_ca_bundle:
        return ssl.create_default_context(cafile=s.tls_ca_bundle)
    return bool(s.tls_verify)


def describe_models(settings: Settings | None = None) -> dict[str, str]:
    """로그·보관 파일에 남길 모델 식별(공급자와 모델 이름. 주소의 비밀 값·키는 넣지 않는다)."""
    s = settings or get_settings()
    return {"llm_provider": s.llm_provider, "llm_model": s.model_id, "embed_provider": s.embed_provider, "embed_model": s.embed_model_id}


def get_llm(settings: Settings | None = None, **kwargs: Any):
    """채팅 모델을 만든다. `LLM_PROVIDER` 가 `bedrock`(기본) 이면 Bedrock Converse, `openai` 면 OpenAI 호환 API(사내 LLM 등).

    temperature 는 0 으로 고정한다(재현성). 엔드포인트·키·인증서는 설정에서만 읽는다.
    """
    s = settings or get_settings()
    kwargs.setdefault("temperature", 0)
    if s.llm_provider == "openai":
        return _openai_chat(s, **kwargs)
    if s.llm_provider != "bedrock":
        raise ValueError(f"LLM_PROVIDER 는 bedrock 또는 openai 여야 합니다(받은 값: {s.llm_provider!r})")
    from botocore.config import Config
    from langchain_aws import ChatBedrockConverse

    if s.tls_ca_bundle:
        os.environ.setdefault("AWS_CA_BUNDLE", s.tls_ca_bundle)  # boto3 가 사내 CA 를 쓰게 한다
    # 동시 묶음 리뷰에서 스로틀링(ThrottlingException)이 나면 적응형 재시도로 버틴다. 긴 응답을 위해 읽기 시간 제한도 늘린다.
    kwargs.setdefault("config", Config(retries={"max_attempts": 8, "mode": "adaptive"}, read_timeout=max(60, s.llm_timeout_sec)))
    if s.llm_endpoint_url:
        kwargs.setdefault("endpoint_url", s.llm_endpoint_url)
    return ChatBedrockConverse(model=s.model_id, region_name=s.region, **kwargs)


def _openai_chat(s: Settings, **kwargs: Any):
    """OpenAI 호환 엔드포인트용 채팅 모델. 구조화 출력은 호환 서버에서 가장 널리 지원되는 함수 호출 방식을 기본으로 쓴다."""
    import httpx
    from langchain_openai import ChatOpenAI

    class CompatChat(ChatOpenAI):
        def with_structured_output(self, schema: Any, *, method: str = "function_calling", **kw: Any):  # type: ignore[override]
            return super().with_structured_output(schema, method=method, **kw)

    return CompatChat(
        model=s.model_id,
        base_url=s.llm_endpoint_url or None,
        api_key=s.llm_api_key or "not-needed",  # 키가 필요 없는 사내 서버도 클라이언트는 빈 값을 거부한다
        timeout=max(60, s.llm_timeout_sec),
        max_retries=6,
        http_client=httpx.Client(verify=_http_verify(s), timeout=max(60, s.llm_timeout_sec)),
        **kwargs,
    )


def get_embeddings(settings: Settings | None = None):
    """임베딩 모델을 만든다. `EMBED_PROVIDER` 가 `bedrock`(기본, Titan 1024차원) 이면 `model_id` 인자, `openai` 면 OpenAI 호환 API."""
    s = settings or get_settings()
    if s.embed_provider == "openai":
        import httpx
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(
            model=s.embed_model_id,
            base_url=s.embed_endpoint_url or None,
            api_key=s.embed_api_key or s.llm_api_key or "not-needed",
            check_embedding_ctx_length=False,  # 호환 서버는 토큰 단위 분할(tiktoken)을 쓰지 않고 문자열을 그대로 받는다
            http_client=httpx.Client(verify=_http_verify(s), timeout=120),
        )
    if s.embed_provider != "bedrock":
        raise ValueError(f"EMBED_PROVIDER 는 bedrock 또는 openai 여야 합니다(받은 값: {s.embed_provider!r})")
    from langchain_aws import BedrockEmbeddings

    if s.tls_ca_bundle:
        os.environ.setdefault("AWS_CA_BUNDLE", s.tls_ca_bundle)
    extra = {"endpoint_url": s.embed_endpoint_url} if s.embed_endpoint_url else {}
    return BedrockEmbeddings(model_id=s.embed_model_id, region_name=s.region, **extra)
