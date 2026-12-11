"""후속 질문을 위한 리뷰 임시 보관소(SERVICE.md §3 2-2).

끝난 리뷰의 (비밀 값을 가린) 요청 문자열과 answer, 그 뒤의 질문·답 목록을 서버 메모리에 둔다.
TTL·개수 상한이 있고 영구 저장·검색 기능은 없다. 단일 프로세스 전제이며 서버를 재시작하면 사라진다.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from src.guards import mask_secrets


@dataclass
class ReviewEntry:
    """보관된 리뷰 한 건."""

    question: str  # 마스킹된 "메타 헤더 + 빈 줄 + diff"
    answer: str  # 리뷰 answer(마스킹됨)
    created_at: float
    turns: list[dict[str, str]] = field(default_factory=list)  # [{"question","answer"}]
    busy: bool = False  # 이 리뷰의 후속 질문이 처리 중인지
    busy_at: float = 0.0  # 처리 중으로 표시한 시각(연결이 일찍 끊겨 해제가 안 된 경우를 위한 안전장치)
    blocked: int = 0  # 차단된 질문(공격 시도) 횟수. 한도에 닿으면 후속 질문을 잠근다(정책 9)


class ReviewStore:
    """리뷰 id → ReviewEntry. TTL(생성 시점 기준)과 최대 개수를 지킨다."""

    def __init__(
        self, ttl_sec: float = 7200.0, max_items: int = 50, max_turns: int = 15,
        clock: Callable[[], float] = time.monotonic, busy_timeout_sec: float = 1800.0, block_limit: int = 5,
    ) -> None:
        self._busy_timeout = busy_timeout_sec
        self.block_limit = block_limit
        self._ttl = ttl_sec
        self._max = max_items
        self.max_turns = max_turns
        self._clock = clock
        self._lock = threading.Lock()
        self._items: dict[str, ReviewEntry] = {}

    def _purge(self) -> None:
        now = self._clock()
        for rid in [
            r for r, e in self._items.items()
            if now - e.created_at > self._ttl and not (e.busy and now - e.busy_at <= self._busy_timeout)
        ]:
            del self._items[rid]

    def _make_room(self) -> None:
        # 처리 중이 아닌 것 가운데 가장 오래 전에 만든 것부터 버린다. 모두 처리 중이면 잠시 상한을 넘기는 것을 허용한다
        now = self._clock()
        while len(self._items) >= self._max:
            idle = [r for r, e in self._items.items() if not (e.busy and now - e.busy_at <= self._busy_timeout)]
            if not idle:
                return
            del self._items[min(idle, key=lambda r: self._items[r].created_at)]

    def put(self, rid: str, question: str, answer: str, secrets: Iterable[str] = ()) -> None:
        """리뷰를 보관한다. 같은 id 는 덮어쓰고 대화는 새로 시작한다. 저장 전에 비밀 값을 가린다(정책 1·6)."""
        secrets = tuple(secrets)
        q = mask_secrets(question, secrets)[0]
        a = mask_secrets(answer, secrets)[0]
        with self._lock:
            self._items.pop(rid, None)
            self._purge()
            self._make_room()
            self._items[rid] = ReviewEntry(q, a, self._clock())

    def view(self, rid: str) -> dict[str, Any] | None:
        """`GET /followup/{id}` 용 요약. 없거나 만료면 None."""
        with self._lock:
            self._purge()
            e = self._items.get(rid)
            if e is None:
                return None
            return {
                "exists": True,
                "turns": [dict(t) for t in e.turns],
                "turns_used": len(e.turns),
                "max_turns": self.max_turns,
                "locked": e.blocked >= self.block_limit,
                "expires_in_sec": self._remaining(e),
            }

    def begin(self, rid: str) -> tuple[str, dict[str, Any] | None]:
        """후속 질문을 시작한다. 돌려주는 값은 (상태, 스냅샷).

        상태: "ok"(처리 중으로 표시하고 스냅샷을 줌) / "missing"(없음·만료) / "locked"(차단 누적으로 잠김) / "busy"(이전 질문 처리 중) / "limit"(턴 한도).
        """
        with self._lock:
            self._purge()
            e = self._items.get(rid)
            if e is None:
                return "missing", None
            if e.blocked >= self.block_limit:
                return "locked", None
            if e.busy and self._clock() - e.busy_at <= self._busy_timeout:
                return "busy", None
            if len(e.turns) >= self.max_turns:
                return "limit", None
            e.busy = True
            e.busy_at = self._clock()
            return "ok", {
                "question": e.question, "answer": e.answer, "turns": [dict(t) for t in e.turns],
                "turn": len(e.turns) + 1, "max_turns": self.max_turns, "expires_in_sec": self._remaining(e),
            }

    def finish(self, rid: str, qa: tuple[str, str] | None = None, blocked: bool = False) -> None:
        """처리 중 표시를 푼다. `qa` 가 있으면 대화에 한 턴을 더한다(범위 밖·실패 응답은 None 으로 세지 않는다).

        `blocked=True`(공격 시도로 차단된 질문)면 차단 횟수를 올린다. 범위 밖·입력 오류는 올리지 않는다.
        """
        with self._lock:
            e = self._items.get(rid)
            if e is None:
                return
            e.busy = False
            if blocked:
                e.blocked += 1
            if qa is not None:
                e.turns.append({"question": qa[0], "answer": qa[1]})

    def remaining(self, rid: str) -> int:
        """남은 보관 시간(초). 없으면 0."""
        with self._lock:
            e = self._items.get(rid)
            return self._remaining(e) if e else 0

    def _remaining(self, e: ReviewEntry) -> int:
        return max(0, int(self._ttl - (self._clock() - e.created_at)))
