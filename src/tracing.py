"""trace 수집: 단계별 입출력과 검색·읽기 결과(contexts)를 모아 마스킹한 뒤 응답 형식으로 만든다."""
from __future__ import annotations

import threading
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


class TraceCollector(BaseCallbackHandler):
    """LangChain 콜백이면서 단계(step)와 contexts 를 모으는 수집기.

    여러 스레드(묶음 리뷰)가 동시에 기록하므로 잠금을 쓴다. 응답으로 나가는 값은
    모두 `to_trace()`·`to_contexts()` 를 거쳐 비밀 값이 마스킹된다.
    """

    raise_error = False

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets = tuple(s for s in secrets if s)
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
