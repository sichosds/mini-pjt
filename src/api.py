"""FastAPI 진입점: `POST /query`(제출 규약)와 정적 프론트(`/`).

응답은 항상 `{"answer","contexts","trace"}` 세 키를 가진 JSON(UTF-8)이다. 리뷰가 길어질 수 있어(최대 60분)
작업 중에는 JSON 앞에 공백을 주기적으로 흘려 연결이 끊기지 않게 한다(JSON 은 앞 공백을 허용하므로 형식은 그대로다).
실행: `uvicorn src.api:app --port 8000`
"""
from __future__ import annotations

import asyncio
import json
import mimetypes
import threading
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from src.agent import run_review
from src.schemas import QueryRequest
from src.settings import FRONTEND_DIR, get_settings

_retriever: Any = None
_retriever_lock = threading.Lock()


def _shared_retriever() -> Any:
    """검색기(Chroma+BM25)를 프로세스에서 한 번만 만든다. 실패하면 None 을 돌려 에이전트가 안내 문자열로 대응하게 한다."""
    global _retriever
    with _retriever_lock:
        if _retriever is None:
            from src.retriever import get_retriever

            try:
                _retriever = get_retriever()
            except Exception:  # noqa: BLE001 - run_review 가 retriever=None 이면 다시 시도하고 실패를 trace 에 남긴다
                return None
        return _retriever


def _review_sync(question: str, cancel: threading.Event) -> dict[str, Any]:
    """스레드에서 리뷰를 돌린다. 어떤 경우에도 세 키를 가진 dict 를 돌려준다."""
    try:
        return run_review(question, retriever=_shared_retriever(), cancel=cancel)
    except Exception as e:  # noqa: BLE001 - 규약: 키 세 개는 항상 유지
        return {"answer": f"서버 내부 오류({type(e).__name__})로 리뷰하지 못했습니다.", "contexts": [], "trace": []}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """요청 동시 처리 수를 제한하는 세마포어를 만든다(Bedrock 부하 제한)."""
    app.state.gate = asyncio.Semaphore(get_settings().request_concurrency)
    mimetypes.add_type("text/javascript", ".js")  # Windows 레지스트리가 .js 를 text/plain 으로 돌려주는 문제 방지
    mimetypes.add_type("text/javascript", ".mjs")
    yield


app = FastAPI(title="코드 리뷰·변경 영향평가 Agent", lifespan=lifespan)


async def _stream(request: Request, question: str) -> AsyncIterator[bytes]:
    """작업이 끝날 때까지 공백을 흘리다가 최종 JSON 을 보낸다."""
    cancel = threading.Event()

    async def work() -> dict[str, Any]:
        async with request.app.state.gate:
            return await asyncio.to_thread(_review_sync, question, cancel)

    task = asyncio.create_task(work())
    interval = get_settings().keepalive_sec
    try:
        yield b" "  # 헤더를 바로 내보낸다
        while True:
            done, _ = await asyncio.wait({task}, timeout=interval)
            if done:
                break
            if await request.is_disconnected():
                cancel.set()
                return
            yield b" "
        result = task.result()
    except asyncio.CancelledError:
        cancel.set()
        raise
    token = get_settings().github_read_token
    payload = json.dumps(result, ensure_ascii=False)
    if token:  # 마지막 방어선: 어떤 경로로든 서버 토큰이 섞여 있으면 가린다(JSON 구조는 건드리지 않는다)
        payload = payload.replace(token, "[MASKED:SERVER_TOKEN]")
    yield payload.encode("utf-8")


@app.post("/query")
async def query(body: QueryRequest, request: Request) -> StreamingResponse:
    """diff 리뷰 요청. 본문은 `{"question": "메타 헤더 + 빈 줄 + diff"}` 한 필드만 쓴다."""
    return StreamingResponse(
        _stream(request, body.question),
        media_type="application/json; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/health")
async def health() -> dict[str, str]:
    """살아 있는지 확인한다."""
    return {"status": "ok"}


if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
