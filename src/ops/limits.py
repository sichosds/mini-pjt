"""남용 방지: 요청 본문 크기 상한(ASGI 미들웨어)과 접속 IP 별 분당 요청 제한.

로그인이 없는 서비스라 한 사용자가 큰 본문이나 반복 요청으로 메모리·모델 비용을 쓰지 못하게 막는 최소한의 장치다.
제한값은 설정(`MAX_REQUEST_BYTES`, `RATE_LIMIT_QUERY_PER_MIN`, `RATE_LIMIT_FOLLOWUP_PER_MIN`)이며 진행 조회(GET)는 제한하지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from typing import Any, Awaitable, Callable

DRAIN_TIMEOUT_SEC = 5.0  # 상한을 넘은 본문을 읽어서 버리는 최대 시간

Scope = dict[str, Any]
Message = dict[str, Any]


class _TooLarge(Exception):
    """본문이 상한을 넘었다."""


def limit_body(path: str, text: str, status: int, *, reason: str) -> tuple[bytes, list[tuple[bytes, bytes]]]:
    """제한 응답 본문. `/query` 규약대로 answer·contexts·trace 세 키를 항상 두고, `/followup` 에는 meta 도 둔다."""
    body: dict[str, Any] = {"answer": text, "contexts": [], "trace": []}
    if path.startswith("/followup"):
        body["meta"] = {"turn": 0, "max_turns": 0, "in_scope": True, "reason": reason, "expires_in_sec": 0}
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    return data, [(b"content-type", b"application/json; charset=utf-8"), (b"content-length", str(len(data)).encode()), (b"cache-control", b"no-store")]


class BodyLimitMiddleware:
    """POST·PUT·PATCH 본문이 `limit()` 바이트를 넘으면 413 으로 거절한다(Content-Length 가 없는 chunked 전송도 센다)."""

    def __init__(self, app: Callable[..., Awaitable[None]], limit: Callable[[], int]) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Callable[[], Awaitable[Message]], send: Callable[[Message], Awaitable[None]]) -> None:
        if scope["type"] != "http" or scope.get("method") not in ("POST", "PUT", "PATCH"):
            await self.app(scope, receive, send)
            return
        cap = self.limit()
        path = scope.get("path", "")

        async def reject(seen: int = 0) -> None:
            # 본문을 다 받기 전에 응답하고 닫으면 브라우저가 안내문 대신 연결 오류를 보여 준다. 상한의 4배까지는 읽어서 버린 뒤 응답한다(저장하지 않는다).
            async def drain(seen: int) -> None:
                while seen <= cap * 4:
                    msg = await receive()
                    if msg.get("type") != "http.request":
                        return
                    seen += len(msg.get("body", b""))
                    if not msg.get("more_body"):
                        return

            try:
                await asyncio.wait_for(drain(seen), timeout=DRAIN_TIMEOUT_SEC)  # 본문을 안 보내고 붙잡는 요청은 5초 뒤 거절한다
            except asyncio.TimeoutError:
                pass
            mb = cap / (1024 * 1024)
            data, headers = limit_body(path, f"요청이 너무 큽니다(최대 {mb:g}MB). 변경이 크면 파일을 나눠 여러 번 요청해 주세요.", 413, reason="input")
            await send({"type": "http.response.start", "status": 413, "headers": headers})
            await send({"type": "http.response.body", "body": data})

        declared = dict(scope.get("headers") or []).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > cap:
            await reject()
            return
        total = 0
        started = False
        over = False  # 상한을 넘었다. 이후 앱이 보내는 응답(FastAPI 가 본문 파싱 오류로 바꾼 400 등)은 버리고 413 으로 답한다

        async def counted_receive() -> Message:
            nonlocal total, over
            msg = await receive()
            if msg.get("type") == "http.request":
                total += len(msg.get("body", b""))
                if total > cap:
                    over = True
                    raise _TooLarge
            return msg

        async def tracked_send(msg: Message) -> None:
            nonlocal started
            if over and not started:
                return
            if msg.get("type") == "http.response.start":
                started = True
            await send(msg)

        try:
            await self.app(scope, counted_receive, tracked_send)
        except _TooLarge:
            pass
        if over and not started:
            await reject(total)


class RateLimiter:
    """키(접속 IP)별 최근 60초 요청 수를 센다. 메모리에만 두며 오래된 키는 정리한다."""

    WINDOW_SEC = 60.0
    MAX_KEYS = 5000

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, bucket: str, key: str, limit: int) -> int:
        """요청 한 건을 기록한다. 한도 안이면 0, 넘으면 다시 시도할 때까지 남은 초(올림, 최소 1)를 돌려준다. `limit` 0 이하는 제한 없음."""
        if limit <= 0:
            return 0
        now = self._clock()
        with self._lock:
            if (bucket, key) not in self._hits and len(self._hits) >= self.MAX_KEYS:  # 새 키가 들 자리가 없으면 오래 안 온 키를 정리한다
                for k in [k for k, q in self._hits.items() if not q or now - q[-1] > self.WINDOW_SEC]:
                    del self._hits[k]
                while len(self._hits) >= self.MAX_KEYS:  # 1분 안에 키가 계속 새로 생겨도 상한을 넘지 않게 가장 오래된 키부터 버린다
                    del self._hits[min(self._hits, key=lambda k: self._hits[k][-1] if self._hits[k] else 0.0)]
            q = self._hits.setdefault((bucket, key), deque())
            while q and now - q[0] >= self.WINDOW_SEC:
                q.popleft()
            if len(q) >= limit:
                return max(1, int(q[0] + self.WINDOW_SEC - now) + 1)
            q.append(now)
            return 0
