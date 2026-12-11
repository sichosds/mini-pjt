"""사내 LLM 클라이언트(OpenAI 호환 `/chat/completions` 엔드포인트). 표준 라이브러리(urllib)만 쓴다.

도구 호출 방식 두 가지:
- native: 요청에 `tools` 를 실어 보내고 응답의 `tool_calls` 를 읽는다(서버가 function calling 을 지원할 때).
- json:   도구 목록을 프롬프트에 글로 적고, 모델 답변 안의 ```json {"tool": 이름, "args": {...}}``` 블록을 도구 호출로 읽는다
          (도구 호출을 지원하지 않는 모델·서버용).
어느 쪽이든 `chat()` 은 {"content": 글, "tool_calls": [{"id", "name", "args"}]} 를 돌려준다.

설정(`.wiki-kit/config.json` 의 "llm")과 환경 변수:
  endpoint        기본 주소(…/v1) 또는 전체 주소(…/chat/completions). 환경 변수 WIKI_LLM_ENDPOINT 가 있으면 그것을 쓴다
  model           모델 이름(WIKI_LLM_MODEL)
  api key         환경 변수 WIKI_LLM_API_KEY 로만 받는다(설정 파일에 두지 않는다)
  auth_header     인증 헤더 이름(기본 Authorization), auth_scheme 값 앞에 붙일 말(기본 "Bearer", 비우면 키만)
  extra_headers   그 밖에 붙일 헤더(사내 게이트웨이용)
  ca_bundle       사내 인증서(PEM) 경로(WIKI_LLM_CA_BUNDLE), verify_tls false 면 검증 끔(비권장)
  tool_mode       native | json
  timeout_sec, max_retries, temperature, max_tokens
"""
from __future__ import annotations

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional

LLM_DEFAULTS: Dict[str, Any] = {
    "endpoint": "",
    "model": "",
    "auth_header": "Authorization",
    "auth_scheme": "Bearer",
    "extra_headers": {},
    "ca_bundle": "",
    "verify_tls": True,
    "tool_mode": "native",
    "timeout_sec": 180,
    "max_retries": 3,
    "temperature": 0,
    "max_tokens": 4096,
}

_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


class LLMError(RuntimeError):
    """모델 호출 실패(연결·인증·형식). 메시지에 API 키를 넣지 않는다."""


def llm_settings(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """설정 파일의 llm 항목 + 환경 변수(우선)를 합친다."""
    s = dict(LLM_DEFAULTS)
    s.update(cfg.get("llm") or {})
    for key, env in (("endpoint", "WIKI_LLM_ENDPOINT"), ("model", "WIKI_LLM_MODEL"), ("ca_bundle", "WIKI_LLM_CA_BUNDLE"),
                     ("tool_mode", "WIKI_LLM_TOOL_MODE")):
        if os.environ.get(env):
            s[key] = os.environ[env]
    s["api_key"] = os.environ.get("WIKI_LLM_API_KEY", "")
    return s


def chat_url(endpoint: str) -> str:
    """엔드포인트를 `/chat/completions` 전체 주소로 만든다."""
    e = endpoint.strip().rstrip("/")
    if not e:
        raise LLMError("LLM 엔드포인트가 없습니다. config.json 의 llm.endpoint 또는 환경 변수 WIKI_LLM_ENDPOINT 를 설정하세요")
    return e if e.endswith("/chat/completions") else e + "/chat/completions"


class ChatClient:
    """OpenAI 호환 채팅 클라이언트."""

    def __init__(self, settings: Dict[str, Any]) -> None:
        self.s = settings
        self.url = chat_url(settings["endpoint"])
        if not settings.get("model"):
            raise LLMError("LLM 모델 이름이 없습니다. config.json 의 llm.model 또는 WIKI_LLM_MODEL 을 설정하세요")
        if settings.get("ca_bundle"):
            self.ctx: Optional[ssl.SSLContext] = ssl.create_default_context(cafile=settings["ca_bundle"])
        elif not settings.get("verify_tls", True):
            self.ctx = ssl._create_unverified_context()  # noqa: S323 - 설정으로만 켠다(비권장)
        else:
            self.ctx = None
        self.tool_mode = settings.get("tool_mode", "native")

    # ── 요청 ──

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
        key = self.s.get("api_key") or ""
        if key:
            scheme = (self.s.get("auth_scheme") or "").strip()
            h[self.s.get("auth_header") or "Authorization"] = f"{scheme} {key}".strip()
        h.update({str(k): str(v) for k, v in (self.s.get("extra_headers") or {}).items()})
        return h

    def _post(self, body: Dict[str, Any]) -> Dict[str, Any]:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        last = ""
        for attempt in range(int(self.s.get("max_retries", 3)) + 1):
            req = urllib.request.Request(self.url, data=data, headers=self._headers(), method="POST")
            try:
                with urllib.request.urlopen(req, timeout=float(self.s.get("timeout_sec", 180)), context=self.ctx) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:300]
                last = f"HTTP {e.code}: {detail}"
                if e.code in (400, 401, 403, 404, 422):  # 다시 보내도 같은 요청 오류
                    raise LLMError(f"LLM 요청이 거절되었습니다({last})")
            except (urllib.error.URLError, OSError, ValueError) as e:
                last = f"{type(e).__name__}: {str(e)[:200]}"
            time.sleep(min(30, 2 ** attempt))
        raise LLMError(f"LLM 에 연결하지 못했습니다({last})")

    def chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """메시지(OpenAI 형식)와 도구 정의로 한 번 호출한다. 반환: {"content", "tool_calls": [{"id","name","args"}], "raw_message"}."""
        body: Dict[str, Any] = {"model": self.s["model"], "temperature": self.s.get("temperature", 0),
                                "max_tokens": int(self.s.get("max_tokens", 4096))}
        if tools and self.tool_mode == "native":
            body["messages"] = [{k: v for k, v in m.items() if not (m.get("role") == "tool" and k == "name")} for m in messages]
            body["tools"] = [{"type": "function", "function": t} for t in tools]
            body["tool_choice"] = "auto"
        else:
            body["messages"] = to_json_mode(messages, tools or [])
        resp = self._post(body)
        try:
            msg = resp["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"LLM 응답 형식이 OpenAI 호환이 아닙니다: {json.dumps(resp, ensure_ascii=False)[:200]}")
        content = msg.get("content") or ""
        if isinstance(content, list):  # 일부 서버는 블록 목록으로 준다
            content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
        calls: List[Dict[str, Any]] = []
        if tools and self.tool_mode == "native":
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                calls.append({"id": tc.get("id") or f"call_{uuid.uuid4().hex[:8]}", "name": fn.get("name", ""),
                              "args": _parse_args(fn.get("arguments"))})
        elif tools:
            calls = parse_json_calls(content)
        return {"content": content, "tool_calls": calls}


def _parse_args(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {"_invalid": str(raw)[:200]}
    except (TypeError, ValueError):
        return {"_invalid": str(raw)[:200]}


def parse_json_calls(content: str) -> List[Dict[str, Any]]:
    """json 모드: 답변의 ```json {"tool": …, "args": {…}}``` 블록들을 도구 호출로 읽는다."""
    calls = []
    for m in _JSON_BLOCK.finditer(content or ""):
        try:
            obj = json.loads(m.group(1))
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("tool"), str):
            args = obj.get("args") if isinstance(obj.get("args"), dict) else {}
            calls.append({"id": f"call_{uuid.uuid4().hex[:8]}", "name": obj["tool"], "args": args})
    return calls


def to_json_mode(messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """native 형식 대화를 도구 호출이 없는 일반 대화로 바꾼다(도구 설명은 시스템 메시지에, 도구 결과는 user 메시지로)."""
    out: List[Dict[str, Any]] = []
    guide = ""
    if tools:
        lines = ["\n\n## 도구 호출 방법",
                 "도구를 쓰려면 답변에 아래 형식의 블록을 쓴다(한 번에 여러 개 가능). 블록을 쓴 답변은 그 결과를 받은 뒤 이어서 진행한다.",
                 '```json\n{"tool": "도구 이름", "args": {"인자": "값"}}\n```', "도구 목록:"]
        for t in tools:
            lines.append(f"- {t['name']}: {t.get('description', '')} 인자: {json.dumps(t.get('parameters', {}).get('properties', {}), ensure_ascii=False)}")
        guide = "\n".join(lines)
    for m in messages:
        role = m.get("role")
        if role == "system":
            out.append({"role": "system", "content": (m.get("content") or "") + guide})
        elif role == "tool":
            out.append({"role": "user", "content": f"[도구 결과: {m.get('name', '')}]\n{m.get('content', '')}"})
        elif role == "assistant":
            text = m.get("content") or ""
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function") or {}
                text += f"\n```json\n{json.dumps({'tool': fn.get('name'), 'args': _parse_args(fn.get('arguments'))}, ensure_ascii=False)}\n```"
            out.append({"role": "assistant", "content": text.strip() or "(계속)"})
        else:
            out.append({"role": role, "content": m.get("content") or ""})
    return _merge_same_role(out)


def _merge_same_role(msgs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """연속된 같은 역할(user 결과 여러 개 등)을 하나로 합친다(역할이 번갈아야 하는 서버 대비)."""
    out: List[Dict[str, Any]] = []
    for m in msgs:
        if out and out[-1]["role"] == m["role"] and m["role"] in ("user", "assistant"):
            out[-1] = {"role": m["role"], "content": out[-1]["content"] + "\n\n" + m["content"]}
        else:
            out.append(dict(m))
    return out
