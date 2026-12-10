"""trace 수집: 단계별 입출력과 검색·읽기 결과(contexts)를 모아 마스킹한 뒤 응답 형식으로 만든다."""
from __future__ import annotations

import ast
import threading
import time
from typing import Any, Iterable
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

from src.guards import mask_obj, mask_secrets

TRACE_TEXT_LIMIT = 300  # 응답 trace 표시용 절단 길이
CONTEXT_TEXT_LIMIT = 4000  # 응답 contexts 한 건 최대 길이


def _as_text(value: Any) -> str:
    """콜백이 넘기는 값(ToolMessage·dict·str)을 문자열로 바꾼다."""
    content = getattr(value, "content", value)
    return content if isinstance(content, str) else str(content)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + f"… (+{len(text) - limit}자)"


# 진행 단계(실제 파이프라인 순서). 프론트는 key·label·status 를 그대로 그린다.
STAGES: tuple[tuple[str, str], ...] = (
    ("guard", "입력 검사(비밀 값 마스킹·지시문 탐지)"),
    ("workspace", "작업공간 준비(HEAD 가져오기·변경 적용)"),
    ("plan", "변경 파악(변경 파일 묶음 나누기)"),
    ("review", "코드·규칙 조사(문서 검색·파일 읽기·코드 검색)"),
    ("synthesize", "답변 종합(보고서 작성)"),
    ("verify", "근거 검증(인용한 파일·줄·문서 확인)"),
)
_TOOL_LABEL = {"retrieve_docs": "문서 검색", "read_file": "파일 읽기", "grep_code": "코드 검색"}


class ProgressTracker:
    """요청 하나의 실제 진행 상태. 노드가 단계를 알리고 도구 호출이 세부(detail)를 갱신한다.

    노출하는 값은 단계 이름·묶음 번호·도구 이름·파일 경로뿐이며 도구 입력 원문은 담지 않는다(정책 1·6).
    """

    def __init__(self, secrets: Iterable[str] = (), queued: bool = False) -> None:
        self._secrets = tuple(s for s in secrets if s)
        self._lock = threading.Lock()
        self._t0 = time.monotonic()
        self._finished_at: float | None = None
        self._state = "queued" if queued else "running"
        self._status = {key: "pending" for key, _ in STAGES}
        self._batches_total = 0
        self._batches_done = 0
        self._calls: dict[str, int] = {}
        self._last = ""
        self._note = ""

    # ── 노드가 부른다 ──
    def start(self) -> None:
        """대기를 마치고 실행을 시작한다(자리가 났을 때)."""
        with self._lock:
            if self._state == "queued":
                self._state = "running"

    def stage(self, key: str) -> None:
        """key 단계를 시작한다. 이전에 실행 중이던 단계는 끝난 것으로 본다."""
        with self._lock:
            for k, st in self._status.items():
                if st == "running":
                    self._status[k] = "done"
            self._status[key] = "running"

    def set_batches(self, total: int) -> None:
        with self._lock:
            self._batches_total = total

    def batch_done(self) -> None:
        with self._lock:
            self._batches_done += 1

    def note(self, text: str) -> None:
        """단계 설명 한 줄(예: 비밀 값 처리 안내)을 남긴다. 마스킹해서 노출한다."""
        with self._lock:
            self._note = text

    def tool(self, name: str, input_str: str) -> None:
        """도구 호출을 센다. read_file 은 경로만 detail 에 보인다."""
        label = _TOOL_LABEL.get(name, name)
        target = ""
        if name == "read_file":
            try:
                args = ast.literal_eval(input_str) if isinstance(input_str, str) else dict(input_str)
                target = str(args.get("path", ""))[:120]
            except Exception:  # noqa: BLE001 - 경로를 못 읽으면 이름만 보인다
                target = ""
        with self._lock:
            self._calls[name] = self._calls.get(name, 0) + 1
            self._last = f"{label} {target}".strip()

    def finish(self, ok: bool = True, note: str = "") -> None:
        """끝낸다. 실행 중이던 단계는 done, 거치지 않은 단계는 skipped 로 남는다."""
        with self._lock:
            if self._finished_at is not None:  # 이미 닫혔으면(연결 끊김 취소 등) 덮어쓰지 않는다
                return
            for k, st in self._status.items():
                if st == "running":
                    self._status[k] = "done" if ok else "error"
                elif st == "pending":
                    self._status[k] = "skipped"
            self._state = "done" if ok else "error"
            self._note = note or self._note
            self._finished_at = time.monotonic()

    # ── 프론트가 읽는다 ──
    @property
    def finished_at(self) -> float | None:
        return self._finished_at

    @property
    def started_at(self) -> float:
        return self._t0

    def snapshot(self, queue_position: int = 0) -> dict[str, Any]:
        """`GET /progress/{id}` 응답 본문. queue_position 은 대기 중일 때만 0 보다 크다."""
        with self._lock:
            end = self._finished_at or time.monotonic()
            running = next((k for k, st in self._status.items() if st == "running"), "")
            parts: list[str] = []
            if running == "review" and self._batches_total:
                parts.append(f"묶음 {self._batches_done}/{self._batches_total} 검토 완료(동시 진행)")
            if running == "review" and self._calls:
                parts.append(" · ".join(f"{_TOOL_LABEL.get(n, n)} {c}회" for n, c in self._calls.items()))
                if self._last:
                    parts.append(f"최근: {self._last}")
            if self._note:
                parts.append(self._note)
            stages = [{"key": k, "label": lab, "status": self._status[k]} for k, lab in STAGES]
            state, elapsed = self._state, round(end - self._t0, 1)
        detail = mask_secrets(" · ".join(parts), self._secrets)[0]
        return {"state": state, "queue_position": queue_position if state == "queued" else 0,
                "elapsed_sec": elapsed, "stages": stages, "detail": detail}


class ProgressStore:
    """요청 id 별 ProgressTracker 보관소. 끝난 기록은 일정 시간 뒤 지우고 동시 개수에 상한을 둔다."""

    def __init__(self, ttl_sec: float = 600.0, max_items: int = 50) -> None:
        self._ttl = ttl_sec
        self._max = max_items
        self._lock = threading.Lock()
        self._items: dict[str, ProgressTracker] = {}
        self._waiting: list[ProgressTracker] = []  # 자리를 기다리는 요청(도착 순서)

    def _drop(self, rid: str) -> None:
        tracker = self._items.pop(rid, None)
        if tracker in self._waiting:
            self._waiting.remove(tracker)

    def _purge(self) -> None:
        now = time.monotonic()
        for rid in [r for r, t in self._items.items() if t.finished_at and now - t.finished_at > self._ttl]:
            self._drop(rid)
        while len(self._items) >= self._max:  # 상한: 가장 오래 전에 시작한 것부터 버린다
            self._drop(min(self._items, key=lambda r: self._items[r].started_at))

    def create(self, rid: str, secrets: Iterable[str] = ()) -> ProgressTracker:
        """요청을 대기열에 올린다(state=queued). 같은 id 는 덮어쓴다."""
        with self._lock:
            self._drop(rid)
            self._purge()
            tracker = self._items[rid] = ProgressTracker(secrets, queued=True)
            self._waiting.append(tracker)
            return tracker

    def start(self, tracker: ProgressTracker) -> None:
        """자리가 나서 실행을 시작한다. 대기열에서 뺀다."""
        with self._lock:
            if tracker in self._waiting:
                self._waiting.remove(tracker)
        tracker.start()

    def abandon(self, tracker: ProgressTracker, note: str) -> None:
        """대기 중이거나 실행 중인 요청을 취소로 닫는다(연결 끊김)."""
        with self._lock:
            if tracker in self._waiting:
                self._waiting.remove(tracker)
        tracker.finish(ok=False, note=note)

    def get(self, rid: str) -> ProgressTracker | None:
        with self._lock:
            self._purge()
            return self._items.get(rid)

    def snapshot(self, rid: str) -> dict[str, Any] | None:
        """id 의 진행 상태(대기 순번 포함). 모르는 id 는 None."""
        with self._lock:
            self._purge()
            tracker = self._items.get(rid)
            if tracker is None:
                return None
            pos = self._waiting.index(tracker) + 1 if tracker in self._waiting else 0
        return tracker.snapshot(pos)


class TraceCollector(BaseCallbackHandler):
    """LangChain 콜백이면서 단계(step)와 contexts 를 모으는 수집기.

    여러 스레드(묶음 리뷰)가 동시에 기록하므로 잠금을 쓴다. 응답으로 나가는 값은
    모두 `to_trace()`·`to_contexts()` 를 거쳐 비밀 값이 마스킹된다.
    """

    raise_error = False

    def __init__(self, secrets: Iterable[str] = (), progress: ProgressTracker | None = None) -> None:
        self._secrets = tuple(s for s in secrets if s)
        self._progress = progress
        self._lock = threading.Lock()
        self._steps: list[dict[str, str]] = []
        self._contexts: dict[str, str] = {}
        self._pending: dict[UUID, tuple[str, str]] = {}

    # ── 직접 기록 ──
    def add(self, step: str, input: Any = "", output: Any = "") -> None:
        """단계 하나를 기록한다."""
        rec = {"step": step, "input": _as_text(input), "output": _as_text(output)}
        with self._lock:
            self._steps.append(rec)

    def add_context(self, doc_id: str, text: str) -> None:
        """답의 근거로 쓰인 문서 조각·코드 조각을 보관한다. 같은 doc_id 는 한 번만 둔다."""
        with self._lock:
            self._contexts.setdefault(doc_id, text)

    # ── 콜백: 도구 호출 ──
    def on_tool_start(self, serialized: dict[str, Any], input_str: str, *, run_id: UUID, **kwargs: Any) -> None:
        name = (serialized or {}).get("name") or kwargs.get("name") or "tool"
        with self._lock:
            self._pending[run_id] = (str(name), input_str)
        if self._progress is not None:
            self._progress.tool(str(name), input_str)

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            name, args = self._pending.pop(run_id, ("tool", ""))
        self.add(f"tool:{name}", args, _as_text(output))

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            name, args = self._pending.pop(run_id, ("tool", ""))
        self.add(f"tool:{name}", args, f"오류: {error}")

    # ── 응답용 변환 ──
    def to_trace(self) -> list[dict[str, str]]:
        """마스킹·절단한 trace 리스트(`{step, input, output}`)."""
        with self._lock:
            steps = list(self._steps)
        out = []
        for rec in steps:
            masked = mask_obj(rec, self._secrets)
            out.append(
                {
                    "step": masked["step"],
                    "input": _clip(masked["input"], TRACE_TEXT_LIMIT),
                    "output": _clip(masked["output"], TRACE_TEXT_LIMIT),
                }
            )
        return out

    def to_contexts(self) -> list[dict[str, str]]:
        """마스킹한 contexts 리스트(`{doc_id, text}`)."""
        with self._lock:
            items = list(self._contexts.items())
        return [
            {"doc_id": doc_id, "text": _clip(mask_secrets(text, self._secrets)[0], CONTEXT_TEXT_LIMIT)}
            for doc_id, text in items
        ]
