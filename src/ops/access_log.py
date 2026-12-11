"""접속 로그와 리뷰·대화 .md 보관(SERVICE.md 정책 10).

- 접속 로그: 누가·언제·어떤 레포/브랜치/head 로 요청했는지를 하루 단위 JSON Lines 파일(`LOG_DIR/access-YYYY-MM-DD.jsonl`)에 남긴다.
  diff 본문·토큰·비밀 값은 넣지 않는다. 로그를 쓰다 실패해도 요청 처리는 멈추지 않는다.
- 리뷰 보관: 검증 기간에 리뷰 전체 answer 와 후속 대화를 `REVIEW_ARCHIVE_DIR/*.md` 로 남긴다. 켜고 끄기(`REVIEW_ARCHIVE`)는 `.env` 를
  다시 읽어 재시작 없이 반영한다. 서버는 이 파일을 절대 지우거나 덮어쓰지 않는다(새 파일 만들기와 이어 붙이기만 한다). 삭제는 관리자가 직접 한다.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from src.guards import mask_secrets
from src.core.llm import describe_models
from src.core.settings import Settings, get_settings, live_env

logger = logging.getLogger("review.access")
_lock = threading.Lock()
_archive_paths: dict[str, Path] = {}  # 요청 id → 보관 파일(서버가 재시작되면 파일 이름으로 다시 찾는다)
_SAFE_ID = re.compile(r"[^A-Za-z0-9._-]")
_VERDICT = re.compile(r"##\s*결론\s*\n\s*\*\*(승인|변경 요청)\*\*")
_COUNT = re.compile(r"###\s*(치명적|개선사항|사소한 사항)\s*\((\d+)건\)")


@dataclass
class Identity:
    """요청자를 구분하는 정보. 메일·이름은 폴더 `.git/config` 에서 요청자가 보낸 자기 신고 값이라 인증된 신원이 아니다."""

    ip: str = ""
    user_agent: str = ""
    mail: str = ""
    name: str = ""
    forwarded_for: str = ""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def client_identity(request: Any, settings: Settings | None = None, mail: str = "", name: str = "") -> Identity:
    """요청에서 접속자 정보를 뽑는다. 프록시 뒤에서만 `X-Forwarded-For`(`TRUST_PROXY_HEADERS=true`)를 믿는다.

    믿을 때도 가장 오른쪽 값(신뢰하는 프록시 한 단이 붙인 접속 IP)만 쓴다. 왼쪽 값은 클라이언트가 마음대로 넣을 수 있다.
    """
    s = settings or get_settings()
    headers = getattr(request, "headers", {}) or {}
    peer = getattr(getattr(request, "client", None), "host", "") or ""
    forwarded = (headers.get("x-forwarded-for") or "").strip()
    ip = peer
    if s.trust_proxy_headers and forwarded:
        ip = forwarded.split(",")[-1].strip() or peer
    return Identity(ip=ip, user_agent=(headers.get("user-agent") or "")[:200], mail=mail, name=name,
                    forwarded_for=forwarded[:200] if not s.trust_proxy_headers else "")


def _flag(name: str, default: bool) -> bool:
    return live_env(name, "true" if default else "false").strip().lower() in ("1", "true", "yes", "y", "on")


def log_enabled(s: Settings) -> bool:
    return _flag("ACCESS_LOG_ENABLED", s.access_log_enabled)


def archive_enabled(s: Settings) -> bool:
    return _flag("REVIEW_ARCHIVE", s.review_archive)


def _clean(value: Any, secrets: tuple[str, ...]) -> Any:
    """로그에 들어가는 문자열에서 비밀 값을 가린다."""
    if isinstance(value, str):
        return mask_secrets(value, secrets)[0]
    return value


def log_event(event: str, identity: Identity | None = None, settings: Settings | None = None, **fields: Any) -> None:
    """접속 로그 한 줄을 남긴다. 어떤 오류도 밖으로 내보내지 않는다."""
    try:
        s = settings or get_settings()
        if not log_enabled(s):
            return
        secrets = (s.github_read_token, s.llm_api_key, s.embed_api_key)
        row: dict[str, Any] = {"ts": now_iso(), "event": event}
        if identity is not None:
            row.update({"ip": identity.ip, "user_agent": identity.user_agent, "git_mail": identity.mail, "git_name": identity.name})
            if identity.forwarded_for:
                row["x_forwarded_for"] = identity.forwarded_for
        row.update({k: v for k, v in fields.items() if v not in (None, "")})
        row = {k: _clean(v, secrets) for k, v in row.items()}
        line = json.dumps(row, ensure_ascii=False)
        path = Path(s.log_dir) / f"access-{datetime.now().strftime('%Y-%m-%d')}.jsonl"
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception as e:  # noqa: BLE001 - 로그 실패가 서비스를 멈추게 하지 않는다
        logger.warning("접속 로그를 쓰지 못했습니다: %s", type(e).__name__)


def summarize_answer(answer: str) -> dict[str, Any]:
    """리뷰 answer 에서 로그에 남길 결과 요약(결과 종류·결론·등급별 건수)을 뽑는다."""
    text = answer or ""
    if text.startswith("⏱ 연결이 끊겨"):
        outcome = "disconnected"
    elif text.startswith("⏱"):
        outcome = "timeout"
    elif text.startswith("서버 내부 오류"):
        outcome = "error"
    elif "## 결론" in text:
        outcome = "done"
    else:
        outcome = "notice"  # 범위 밖·빈 diff·가져올 수 없는 HEAD 같은 안내 응답
    out: dict[str, Any] = {"outcome": outcome}
    m = _VERDICT.search(text)
    if m:
        out["verdict"] = m.group(1)
    counts = {k: int(v) for k, v in _COUNT.findall(text)}
    if counts:
        out["findings"] = counts
    return out


# ── 리뷰·대화 .md 보관 ──────────────────────────────────────────────


def _fence(text: str) -> str:
    """본문에 ``` 가 있어도 깨지지 않게 감싸는 울타리 문자열."""
    return "~~~~" if "```" in text else "```"


def _demote(markdown: str) -> str:
    """리뷰 answer 의 `##` 제목을 한 단계 낮춰 보관 파일 구조(`## 리뷰 결과`)와 겹치지 않게 한다."""
    return "\n".join(("#" + line) if line.startswith("#") else line for line in (markdown or "").splitlines())


def _find_archive(s: Settings, rid: str) -> Path | None:
    path = _archive_paths.get(rid)
    if path is not None and path.exists():
        return path
    safe = _SAFE_ID.sub("_", rid)
    root = Path(s.review_archive_dir)
    if root.is_dir():
        found = sorted(root.glob(f"*_{safe}.md"))
        if found:
            _archive_paths[rid] = found[0]
            return found[0]
    return None


def archive_review(
    rid: str, question: str, answer: str, trace: list[dict[str, Any]] | None, identity: Identity, *,
    repo_url: str = "", branch: str = "", head_sha: str = "", elapsed_sec: float = 0.0, settings: Settings | None = None,
) -> Path | None:
    """리뷰 한 건을 새 `.md` 로 보관한다. 꺼져 있거나 실패하면 None(요청 처리에는 영향이 없다)."""
    try:
        s = settings or get_settings()
        if not archive_enabled(s):
            return None
        secrets = (s.github_read_token, s.llm_api_key, s.embed_api_key)
        masked = lambda t: mask_secrets(t or "", secrets)[0]  # noqa: E731
        info = summarize_answer(answer)
        models = describe_models(s)
        lines = [
            f"# 리뷰 기록 `{rid}`", "",
            f"- 시각: {now_iso()}",
            f"- 접속 IP: {identity.ip or '알 수 없음'}",
            f"- 사용자 구분(자기 신고, .git/config): {identity.name or '-'} <{identity.mail or '-'}>",
            f"- User-Agent: {identity.user_agent or '-'}",
            f"- 레포: {masked(repo_url) or '-'}",
            f"- 브랜치: {branch or '-'}",
            f"- head_sha: {head_sha or '-'}",
            f"- 모델: {models['llm_provider']} / {models['llm_model']} (임베딩 {models['embed_provider']} / {models['embed_model']})",
            f"- 결과: {info['outcome']}" + (f" · 결론 {info['verdict']}" if "verdict" in info else ""),
            f"- 소요: {elapsed_sec:.0f}초", "",
        ]
        if s.review_archive_include_diff:
            diff = masked(_diff_part(question))
            fence = _fence(diff)
            lines += ["## 요청 diff", "", f"{fence}diff", diff.rstrip("\n"), fence, ""]
        lines += ["## 리뷰 결과", "", _demote(masked(answer)).rstrip(), ""]
        if s.review_archive_include_trace:
            blob = masked(json.dumps(trace or [], ensure_ascii=False, indent=1))
            lines += ["## trace", "", "```json", blob, "```", ""]
        safe = _SAFE_ID.sub("_", rid)
        root = Path(s.review_archive_dir)
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = root / f"{stamp}_{safe}.md"
        with _lock:
            n = 1
            while path.exists():  # 절대 덮어쓰지 않는다
                n += 1
                path = root / f"{stamp}-{n}_{safe}.md"
            path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
        _archive_paths[rid] = path
        return path
    except Exception as e:  # noqa: BLE001
        logger.warning("리뷰 보관 파일을 쓰지 못했습니다: %s", type(e).__name__)
        return None


def _diff_part(question: str) -> str:
    """요청 문자열에서 메타 헤더를 뺀 diff 본문."""
    from src.code_source.diffs import parse_question

    return parse_question(question).diff


def archive_followup(
    rid: str, turn: int, question: str, answer: str, reason: str, *, counted: bool, elapsed_sec: float = 0.0,
    settings: Settings | None = None,
) -> Path | None:
    """후속 질문·답변을 리뷰 보관 파일 끝에 이어 붙인다. 파일이 없으면(보관이 꺼져 있던 리뷰) 만들지 않는다."""
    try:
        s = settings or get_settings()
        if not archive_enabled(s):
            return None
        path = _find_archive(s, rid)
        if path is None:
            return None
        secrets = (s.github_read_token, s.llm_api_key, s.embed_api_key)
        masked = lambda t: mask_secrets(t or "", secrets)[0]  # noqa: E731
        label = f"후속 질문 {turn}" if counted else "후속 질문(턴에 세지 않음)"
        body = [
            "", f"## {label}", "",
            f"- 시각: {now_iso()} · reason: {reason} · 소요: {elapsed_sec:.0f}초", "",
            "### 질문", "", _quote(masked(question)), "",
            "### 답변", "", _demote(_demote(masked(answer))).rstrip(), "",
        ]
        with _lock, path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(body))
        return path
    except Exception as e:  # noqa: BLE001
        logger.warning("후속 질문을 보관 파일에 잇지 못했습니다: %s", type(e).__name__)
        return None


def _quote(text: str) -> str:
    return "\n".join("> " + line for line in (text or "").splitlines()) or "> (비어 있음)"


def identity_dict(identity: Identity) -> dict[str, str]:
    return asdict(identity)
