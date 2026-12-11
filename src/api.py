"""FastAPI 진입점: `POST /query`(제출 규약)와 정적 프론트(`/`).

응답은 항상 `{"answer","contexts","trace"}` 세 키를 가진 JSON(UTF-8)이다. 리뷰가 길어질 수 있어(최대 60분)
작업 중에는 JSON 앞에 공백을 주기적으로 흘려 연결이 끊기지 않게 한다(JSON 은 앞 공백을 허용하므로 형식은 그대로다).
실행: `uvicorn src.api:app --port 8000`
"""
from __future__ import annotations

import asyncio
import hmac
import json
import mimetypes
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from src.ops.access_log import (
    Identity, archive_followup, archive_review, client_identity, log_event, summarize_answer,
)
from src.ops.limits import BodyLimitMiddleware, RateLimiter, limit_body
from src.agent import run_review
from src.code_source.diffs import parse_question
from src.core.llm import describe_models
from src.chat.followup import run_followup
from src.chat.review_store import ReviewStore
from src.core.schemas import FollowupRequest, QueryRequest
from src.core.settings import FRONTEND_DIR, get_settings
from src.tracing import ProgressStore, ProgressTracker

_retriever: Any = None
_progress = ProgressStore()  # 요청 id → 진행 상태(GET /progress/{id})
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_retriever_lock = threading.Lock()
_reviews: ReviewStore | None = None  # 후속 질문용 리뷰 보관소(처음 쓸 때 설정으로 만든다)
_reviews_lock = threading.Lock()
_limiter = RateLimiter()  # 접속 IP 별 분당 요청 수(리뷰·후속 질문)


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


def _review_store() -> ReviewStore:
    """후속 질문용 보관소를 프로세스에서 한 번만 만든다(TTL·개수·턴 한도는 설정값)."""
    global _reviews
    with _reviews_lock:
        if _reviews is None:
            s = get_settings()
            _reviews = ReviewStore(s.review_ttl_sec, s.review_store_max, s.followup_max_turns, block_limit=s.followup_block_limit)
        return _reviews


def _record_review(ctx: tuple[Identity, str, float] | None, question: str, result: dict[str, Any]) -> None:
    """끝난 리뷰를 접속 로그에 남기고(켜져 있으면) .md 로 보관한다. 실패해도 응답에는 영향이 없다."""
    if ctx is None:
        return
    ident, log_id, t0 = ctx
    s = get_settings()
    parsed = parse_question(question)
    elapsed = time.monotonic() - t0
    info = summarize_answer(result.get("answer", ""))
    log_event(
        "query", ident, s, request_id=log_id, repo_url=parsed.repo_url, branch=parsed.branch, head_sha=parsed.head_sha,
        files=len(re.findall(r"^diff --git ", parsed.diff, re.M)), diff_bytes=len(parsed.diff.encode("utf-8")),
        elapsed_sec=round(elapsed, 1), **info, **describe_models(s),
    )
    archive_review(log_id, question, result.get("answer", ""), result.get("trace"), ident, repo_url=parsed.repo_url,
                   branch=parsed.branch, head_sha=parsed.head_sha, elapsed_sec=elapsed, settings=s)


def _review_sync(
    question: str, cancel: threading.Event, progress: ProgressTracker | None = None, review_id: str = "",
    ctx: tuple[Identity, str, float] | None = None,
) -> dict[str, Any]:
    """스레드에서 리뷰를 돌린다. 어떤 경우에도 세 키를 가진 dict 를 돌려준다. `review_id` 가 있으면 끝난 리뷰를 후속 질문용으로 보관한다."""
    record = None
    if review_id:
        token = get_settings().github_read_token
        record = lambda q, a: _review_store().put(review_id, q, a, [token])  # noqa: E731
    try:
        result = run_review(question, retriever=_shared_retriever(), cancel=cancel, progress=progress, record=record)
    except Exception as e:  # noqa: BLE001 - 규약: 키 세 개는 항상 유지
        if progress is not None:
            progress.finish(ok=False)
        result = {"answer": f"서버 내부 오류({type(e).__name__})로 리뷰하지 못했습니다.", "contexts": [], "trace": []}
    _record_review(ctx, question, result)
    return result


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """요청 동시 처리 수를 제한하는 세마포어를 만든다(Bedrock 부하 제한)."""
    app.state.gate = asyncio.Semaphore(get_settings().request_concurrency)
    mimetypes.add_type("text/javascript", ".js")  # Windows 레지스트리가 .js 를 text/plain 으로 돌려주는 문제 방지
    mimetypes.add_type("text/javascript", ".mjs")
    yield


app = FastAPI(title="코드 리뷰·변경 영향평가 Agent", lifespan=lifespan)
app.add_middleware(BodyLimitMiddleware, limit=lambda: get_settings().max_request_bytes)  # 본문 상한(기본 10MB) 초과는 413

_CONTRACT_PATHS = ("/query", "/followup")  # 응답 본문 규약(세 키, /followup 은 meta 도)을 지키는 경로


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError) -> Response:
    """본문이 JSON 이 아니거나 필드가 빠진 요청. `/query`·`/followup` 은 규약의 키와 charset=utf-8 을 유지해 422 로 답한다."""
    if request.url.path not in _CONTRACT_PATHS:
        return await request_validation_exception_handler(request, exc)
    shape = '{"review_id": "...", "question": "..."}' if request.url.path == "/followup" else '{"question": "..."}'
    data, _ = limit_body(request.url.path, f"요청 형식이 올바르지 않습니다. 본문은 {shape} 형태의 JSON 이어야 합니다.", 422, reason="input")
    return Response(content=data, status_code=422, media_type="application/json; charset=utf-8", headers={"Cache-Control": "no-store"})


_VISIT_PATHS = ("/", "/index.html")  # 첫 화면 접속만 기록한다(정적 파일·API 호출은 제외)


@app.middleware("http")
async def visit_log(request: Request, call_next: Callable[[Request], Any]) -> Any:
    """첫 화면(GET /) 접속을 접속 로그에 남긴다. 로그 실패는 응답에 영향을 주지 않는다."""
    if request.method == "GET" and request.url.path in _VISIT_PATHS:
        log_event("visit", client_identity(request, get_settings()), get_settings(), path=request.url.path)
    return await call_next(request)


async def _stream(
    request: Request, job: Callable[[threading.Event], dict[str, Any]], progress: ProgressTracker | None = None,
    on_unstarted: Callable[[], None] | None = None,
) -> AsyncIterator[bytes]:
    """`job(cancel)` 이 끝날 때까지 공백을 흘리다가 최종 JSON 을 보낸다. `on_unstarted` 는 실행을 시작하기 전에 취소됐을 때 부른다."""
    cancel = threading.Event()
    started = False  # 자리를 얻어 실제로 실행을 시작했는지

    async def work() -> dict[str, Any]:
        nonlocal started
        async with request.app.state.gate:  # 동시 처리 수를 넘으면 여기서 순서를 기다린다
            started = True
            if progress is not None:
                _progress.start(progress)
            return await asyncio.to_thread(job, cancel)

    def abort() -> None:
        """연결이 끊겼다. 대기 중이면 작업을 취소하고, 실행 중이면 다음 확인 지점에서 멈추게 한다(자리는 스레드가 끝나야 반납)."""
        cancel.set()
        if not started:
            task.cancel()
            if on_unstarted is not None:
                on_unstarted()
        if progress is not None:
            _progress.abandon(progress, "연결이 끊겨 취소")

    task = asyncio.create_task(work())
    interval = get_settings().keepalive_sec
    try:
        yield b" "  # 헤더를 바로 내보낸다
        while True:
            done, _ = await asyncio.wait({task}, timeout=interval)
            if done:
                break
            if await request.is_disconnected():
                abort()
                return
            yield b" "
        result = task.result()
    except asyncio.CancelledError:
        abort()
        raise
    token = get_settings().github_read_token
    payload = json.dumps(result, ensure_ascii=False)
    if token:  # 마지막 방어선: 어떤 경로로든 서버 토큰이 섞여 있으면 가린다(JSON 구조는 건드리지 않는다)
        payload = payload.replace(token, "[MASKED:SERVER_TOKEN]")
    yield payload.encode("utf-8")


def _rate_limited(request: Request, bucket: str, limit: int) -> Response | None:
    """접속 IP 의 분당 요청 수가 한도를 넘으면 429 응답을, 아니면 None 을 돌려준다. 한도를 넘은 요청은 모델을 부르지 않는다."""
    s = get_settings()
    ident = client_identity(request, s)
    wait = _limiter.hit(bucket, ident.ip, limit)
    if not wait:
        return None
    log_event("rate_limited", ident, s, path=request.url.path, retry_after_sec=wait)
    data, _ = limit_body(request.url.path, f"요청이 너무 잦습니다. 약 {wait}초 뒤에 다시 시도해 주세요(접속 IP 당 분당 {limit}건).", 429, reason="rate")  # 턴 한도(limit)와 구분한다: 기다리면 풀린다
    return Response(content=data, status_code=429, media_type="application/json; charset=utf-8", headers={"Retry-After": str(wait), "Cache-Control": "no-store"})


@app.post("/query")
async def query(body: QueryRequest, request: Request) -> Response:
    """diff 리뷰 요청. 본문은 `{"question": "메타 헤더 + 빈 줄 + diff"}` 한 필드만 쓴다."""
    limited = _rate_limited(request, "query", get_settings().rate_limit_query_per_min)
    if limited is not None:
        return limited
    rid = request.headers.get("x-request-id", "")
    # X-Request-Id 가 올바른 형식이면 진행 상황을 기록한다. 없거나 틀리면 지금처럼 기록 없이 동작한다.
    progress = _progress.create(rid, [get_settings().github_read_token]) if _REQUEST_ID.match(rid) else None
    head = parse_question(body.question)
    ident = client_identity(request, get_settings(), head.author_mail, head.author_name)
    ctx = (ident, rid if progress else uuid.uuid4().hex[:16], time.monotonic())  # 접속 로그·보관용(요청 수신 시점부터 잰다)
    return StreamingResponse(
        _stream(request, lambda cancel: _review_sync(body.question, cancel, progress, rid if progress else "", ctx), progress),
        media_type="application/json; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _followup_body(answer: str, *, turn: int, in_scope: bool = True, expires: int = 0, reason: str = "ok",
                   contexts: list | None = None, trace: list | None = None) -> dict[str, Any]:
    """`/followup` 응답 본문. 오류 응답도 같은 네 키를 가진다."""
    return {"answer": answer, "contexts": contexts or [], "trace": trace or [],
            "meta": {"turn": turn, "max_turns": _review_store().max_turns, "in_scope": in_scope, "reason": reason, "expires_in_sec": expires}}


def _log_followup(ident: Identity, rid: str, snap: dict[str, Any], question: str, *, reason: str, turn: int, elapsed: float,
                  blocked: bool = False, status: int = 200) -> None:
    """후속 질문 한 건을 접속 로그에 남긴다(질문 본문은 넣지 않는다. 보관이 켜져 있으면 .md 에 있다)."""
    head = parse_question(snap["question"])
    ident = Identity(ident.ip, ident.user_agent, head.author_mail, head.author_name, ident.forwarded_for)
    log_event("followup", ident, get_settings(), request_id=rid, repo_url=head.repo_url, branch=head.branch, head_sha=head.head_sha,
              turn=turn, reason=reason, blocked=blocked or None, status=status, question_chars=len(question or ""),
              elapsed_sec=round(elapsed, 1))


def _followup_sync(rid: str, snap: dict[str, Any], question: str, cancel: threading.Event, ident: Identity | None = None) -> dict[str, Any]:
    """스레드에서 후속 질문에 답한다. 끝나면 처리 중 표시를 풀고, 답변한 경우에만 대화에 한 턴을 더한다."""
    store = _review_store()
    counted = False
    t0 = time.monotonic()
    try:
        try:
            out = run_followup(snap, question, retriever=_shared_retriever(), cancel=cancel)
        except Exception as e:  # noqa: BLE001 - 응답 형식은 항상 지킨다
            out = {"answer": f"서버 내부 오류({type(e).__name__})로 답하지 못했습니다.", "contexts": [], "trace": [], "in_scope": True,
                   "reason": "ok", "counted": False, "blocked": False}
        counted = bool(out["counted"])
    finally:
        store.finish(rid, (question.strip(), out["answer"]) if counted else None, blocked=bool(out.get("blocked")))
    used = snap["turn"] if counted else snap["turn"] - 1
    elapsed = time.monotonic() - t0
    if ident is not None:
        _log_followup(ident, rid, snap, question, reason=out["reason"], turn=used, elapsed=elapsed, blocked=bool(out.get("blocked")))
    archive_followup(rid, snap["turn"], question.strip(), out["answer"], out["reason"], counted=counted, elapsed_sec=elapsed)
    return _followup_body(out["answer"], turn=used, in_scope=out["in_scope"], reason=out["reason"], expires=store.remaining(rid),
                          contexts=out["contexts"], trace=out["trace"])


@app.post("/followup", response_model=None)
async def followup(body: FollowupRequest, request: Request) -> Response:
    """리뷰 결과에 이어지는 후속 질문(규약 밖 보조 엔드포인트). 본문은 `{"review_id","question"}`."""
    limited = _rate_limited(request, "followup", get_settings().rate_limit_followup_per_min)
    if limited is not None:
        return limited
    rid = body.review_id
    store = _review_store()
    status, snap = store.begin(rid) if _REQUEST_ID.match(rid) else ("missing", None)
    if snap is None:
        used = (store.view(rid) or {}).get("turns_used", 0) if status != "missing" else 0
        text, code = {
            "missing": ("이 리뷰의 기록이 없거나 만료됐습니다. 리뷰를 다시 요청해 주세요.", 404),
            "locked": ("차단된 질문이 반복돼 이 리뷰의 후속 질문을 닫았습니다. 필요하면 새 리뷰를 요청해 주세요.", 403),
            "busy": ("이 리뷰의 이전 질문을 처리하는 중입니다. 답변이 오면 다시 질문해 주세요.", 409),
            "limit": (f"이 리뷰에 대한 질문은 최대 {store.max_turns}턴까지입니다. 새 리뷰를 요청해 주세요.", 429),
        }[status]
        ident = client_identity(request, get_settings())
        log_event("followup", ident, get_settings(), request_id=rid, reason=status, status=code, turn=used)
        return JSONResponse(_followup_body(text, turn=used, expires=store.remaining(rid), reason=status), status_code=code,
                            headers={"Cache-Control": "no-store"})
    ident = client_identity(request, get_settings())
    return StreamingResponse(
        _stream(request, lambda cancel: _followup_sync(rid, snap, body.question, cancel, ident), on_unstarted=lambda: store.finish(rid)),
        media_type="application/json; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/followup/{review_id}")
async def followup_state(review_id: str) -> JSONResponse:
    """보관된 리뷰의 후속 대화 상태(`{exists, turns, turns_used, max_turns, expires_in_sec}`). 없거나 만료면 404."""
    view = _review_store().view(review_id) if _REQUEST_ID.match(review_id) else None
    if view is None:
        raise HTTPException(status_code=404, detail="리뷰 기록이 없거나 만료됐습니다")
    return JSONResponse(view, headers={"Cache-Control": "no-store"})


@app.get("/progress/{request_id}")
async def progress(request_id: str) -> JSONResponse:
    """실행 중인 리뷰의 단계 진행(`{state, elapsed_sec, stages, detail}`). 모르는 id 는 404."""
    snap = _progress.snapshot(request_id) if _REQUEST_ID.match(request_id) else None
    if snap is None:
        raise HTTPException(status_code=404, detail="알 수 없는 요청 id 입니다")
    return JSONResponse(snap, headers={"Cache-Control": "no-store"})


@app.get("/health")
async def health() -> dict[str, str]:
    """살아 있는지 확인한다."""
    return {"status": "ok"}


def _is_local_request(request: Request) -> bool:
    """서버와 같은 PC(루프백)에서 온 요청인지 본다. 프록시를 거친 흔적(X-Forwarded-For·Forwarded)이 있으면 아니다."""
    host = request.client.host if request.client else ""
    via_proxy = bool(request.headers.get("x-forwarded-for") or request.headers.get("forwarded"))
    return host in ("127.0.0.1", "::1", "localhost") and not via_proxy


def _admin_key_ok(request: Request) -> bool:
    """`ADMIN_KEY` 가 설정돼 있으면 `X-Admin-Key` 헤더가 같아야 한다(타이밍 공격을 피하려 상수 시간 비교). 설정이 없으면 통과."""
    key = get_settings().admin_key
    return not key or hmac.compare_digest(request.headers.get("x-admin-key", "").encode("utf-8"), key.encode("utf-8"))


def _reindex_sync() -> dict[str, Any]:
    """지식 폴더를 벡터DB 에 맞추고(바뀐 조각만 임베딩) 검색기를 새로 만들어 바꿔 끼운다.

    진행 중인 리뷰는 예전 검색기를 끝까지 쓰고, 이후 요청부터 새 검색기를 쓴다. 컬렉션을 지우지 않으므로 중간에 깨지지 않는다.
    """
    global _retriever
    from src.retriever import get_retriever, knowledge_report, sync_knowledge

    t0 = time.monotonic()
    s = get_settings()
    result = sync_knowledge(settings=s)
    fresh = get_retriever(settings=s)  # BM25 를 새 문서로 다시 만들고 벡터 저장소에 연결한다
    with _retriever_lock:
        _retriever = fresh
    report = knowledge_report()
    return {"ok": True, **result, "files": report["files"], "skipped_files": report["skipped_files"], "empty_files": report["empty_files"],
            "renumbered_titles": report["renumbered_titles"], "seconds": round(time.monotonic() - t0, 1)}


_reindex_lock = threading.Lock()


@app.post("/admin/reindex")
async def admin_reindex(request: Request) -> JSONResponse:
    """지식 문서(RAG)를 다시 읽어 반영한다. 규약 밖 관리용이며 서버와 같은 PC 에서 온 요청만 받는다.

    언제 쓰나: 위키 `.md` 를 고친 뒤. 서버를 재시작하지 않아도 되고, 바뀐 조각만 임베딩한다(비용·시간 절약).
    """
    if not _is_local_request(request) or not _admin_key_ok(request):
        return JSONResponse({"ok": False, "error": "서버와 같은 PC 에서, 관리 키(설정 시)와 함께 호출해야 합니다"}, status_code=403)
    if not _reindex_lock.acquire(blocking=False):
        return JSONResponse({"ok": False, "error": "이미 지식 문서를 갱신하는 중입니다"}, status_code=409)
    try:
        result = await asyncio.to_thread(_reindex_sync)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except Exception as e:  # noqa: BLE001 - 실패해도 서버와 기존 검색기는 그대로 둔다
        return JSONResponse({"ok": False, "error": f"갱신하지 못했습니다({type(e).__name__}). 기존 검색은 그대로 동작합니다"}, status_code=500)
    finally:
        _reindex_lock.release()


if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
