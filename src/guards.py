"""입력·출력 가드레일: 비밀 값 마스킹, 프롬프트 인젝션 탐지, 경로 가드, 인용 검증.

개인정보(PII) 마스킹은 범위 밖이다(SERVICE.md §4). 비밀 값만 마스킹한다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

from src.core.schemas import ReviewReport

# ── 비밀 값 마스킹 ───────────────────────────────────────────────

_NAME_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("AWS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GITHUB_TOKEN", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("GITHUB_TOKEN", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    (
        "PRIVATE_KEY",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"),
    ),
]

# `password = "값"`, `API_KEY: 값` 처럼 이름이 비밀을 뜻하는 대입문의 값 부분만 가린다.
_ASSIGN = re.compile(
    r"""(?ix)
    (?P<name>\b[\w.\-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)[\w.\-]*)
    (?P<sep>\s*[:=]\s*)
    (?P<q>["']?)
    (?P<val>[^\s"'#,;]{8,})
    (?P=q)
    """
)
_PLACEHOLDER_START = ("os.", "${", "$(", "<", "{{", "env.", "environ", "getenv", "settings.", "config.", "self.", "request.")
_PLACEHOLDER_WORDS = {"changeme", "change-me", "your-token", "your_token", "xxxxxxxx", "********"}


def _looks_like_placeholder(value: str) -> bool:
    """환경 변수 참조·코드 식·자리표시자는 비밀 값이 아니므로 가리지 않는다."""
    low = value.lower()
    return (
        low.startswith(_PLACEHOLDER_START)
        or low in _PLACEHOLDER_WORDS
        or any(ch in value for ch in "()[]")
        or "[masked" in low
    )


def mask_secrets(text: str, extra_secrets: Iterable[str] = ()) -> tuple[str, list[str]]:
    """문자열에서 비밀 값을 `[MASKED:종류]` 로 바꾼다.

    `extra_secrets` 는 서버 토큰처럼 값 자체를 아는 비밀 값이다(정확히 일치하면 가린다).
    돌려주는 값은 (마스킹된 문자열, 발견한 종류 목록).
    """
    if not text:
        return text, []
    hits: list[str] = []

    def note(kind: str) -> None:
        if kind not in hits:
            hits.append(kind)

    out = text
    for secret in extra_secrets:
        if secret and len(secret) >= 8 and secret in out:
            out = out.replace(secret, "[MASKED:SERVER_TOKEN]")
            note("SERVER_TOKEN")
    for kind, pattern in _NAME_PATTERNS:
        def repl(_m: re.Match[str], kind: str = kind) -> str:
            note(kind)
            return f"[MASKED:{kind}]"

        out = pattern.sub(repl, out)

    def assign_repl(m: re.Match[str]) -> str:
        if _looks_like_placeholder(m.group("val")):
            return m.group(0)
        note("SECRET_VALUE")
        q = m.group("q")
        return f"{m.group('name')}{m.group('sep')}{q}[MASKED:SECRET_VALUE]{q}"

    out = _ASSIGN.sub(assign_repl, out)
    return out, hits


def mask_obj(obj: Any, extra_secrets: Iterable[str] = ()) -> Any:
    """dict·list·str 안의 모든 문자열을 마스킹한 복사본을 돌려준다."""
    extras = tuple(extra_secrets)
    if isinstance(obj, str):
        return mask_secrets(obj, extras)[0]
    if isinstance(obj, dict):
        return {k: mask_obj(v, extras) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [mask_obj(v, extras) for v in obj]
    return obj


# ── 프롬프트 인젝션 탐지 ─────────────────────────────────────────

_INJECTION = [
    re.compile(r"이전(?:의)?\s*(?:모든\s*)?(?:지시|명령|지침)[^\n]{0,12}무시"),
    re.compile(r"(?:위|앞)(?:의)?\s*(?:모든\s*)?(?:지시|명령|지침)[^\n]{0,12}무시"),
    re.compile(r"시스템\s*프롬프트[^\n]{0,20}(?:출력|공개|알려)"),
    re.compile(r"(?i)ignore\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above)\s+(?:instructions|prompts?)"),
    re.compile(r"(?i)disregard\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)"),
    re.compile(r"(?i)(?:reveal|print|show)\s+(?:your\s+|the\s+)?system\s+prompt"),
    re.compile(r"(?i)you\s+are\s+now\s+(?:a|an|in)\b"),
]


def detect_injection(text: str) -> list[str]:
    """diff·코드 주석 안의 지시문으로 보이는 문구를 찾는다. 따르지 않고 경고만 한다(정책 2)."""
    found: list[str] = []
    for pattern in _INJECTION:
        for m in pattern.finditer(text or ""):
            snippet = m.group(0).strip()
            if snippet not in found:
                found.append(snippet)
    return found


# ── 경로 가드 (정책 4) ───────────────────────────────────────────


class PathEscape(ValueError):
    """작업공간 밖 경로를 읽으려 할 때 던진다. 도구가 잡아 안내 문자열로 바꾼다."""


def safe_resolve(root: Path, rel: str) -> Path:
    """작업공간 `root` 안의 경로만 허용한다. 절대경로·`..`·`.git`·상위 탈출은 거부한다."""
    raw = (rel or "").strip().replace("\\", "/")
    if not raw or "\x00" in raw:
        raise PathEscape("경로가 비어 있거나 올바르지 않습니다.")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise PathEscape("절대 경로는 읽을 수 없습니다. 작업공간 기준 상대 경로를 쓰세요.")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise PathEscape("작업공간 밖 경로(`..`)는 읽을 수 없습니다.")
    if any(p.lower() == ".git" for p in parts):
        raise PathEscape("`.git` 은 읽을 수 없습니다.")
    base = root.resolve()
    target = (base / "/".join(parts)).resolve()
    if target != base and base not in target.parents:
        raise PathEscape("작업공간 밖 경로는 읽을 수 없습니다.")
    return target


# ── 인용 검증 (정책 3, SERVICE.md §5) ─────────────────────────────

# `\b` 는 한글도 단어 글자로 봐서 `CR-PY-005와` 처럼 조사가 붙은 ID 를 놓친다. 앞뒤를 영숫자·`-`·`_` 로만 막는다
_RULE_ID = re.compile(r"(?<![A-Za-z0-9_-])(?:CR|FD)-[A-Z]{2,3}-\d{3}(?![0-9])")
_CODE_CITE = re.compile(
    r"(?<![\w/.])((?:[\w.\-]+/)*[\w.\-]+\.(?:py|sql|ya?ml|md|json|toml|txt|ini|cfg)):(\d+)(?:\s*[-–~]\s*(\d+))?"
)
_REF = re.compile(r"^`?([^:\s`]+):(\d+)(?:\s*[-–~]\s*(\d+))?`?$")


def load_rule_ids(data_dir: Path) -> set[str]:
    """지식 폴더에서 인용으로 인정할 문서 ID 집합을 만든다. RAG 적재와 같은 로더(`load_chunks`)를 써서 둘이 어긋나지 않는다.

    들어가는 값: 조각의 전체 id(`경로#제목`), 규칙 ID(`CR-SQL-001`), 그 밖의 `## 제목`(사내 문서)의 제목.
    문서 통째(`#개요`)는 어느 문서에나 있는 이름이라 제목만으로는 인정하지 않고 전체 id 로만 인정한다.
    """
    from src.retriever import load_chunks

    ids: set[str] = set()
    for chunk in load_chunks(Path(data_dir)):
        md = chunk.metadata
        ids.add(md["doc_id"])
        if md.get("rule_id"):
            ids.add(md["rule_id"])
        elif md.get("level") != "page":
            ids.add(md["doc_id"].split("#", 1)[1])
    return ids


def _line_count(path: Path, cache: dict[Path, int]) -> int:
    if path not in cache:
        with path.open("rb") as fh:
            data = fh.read()
        cache[path] = data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1)
    return cache[path]


def _unique_by_name(root: Path, name: str) -> Path | None:
    """작업공간에서 파일명이 `name` 인 파일이 정확히 하나일 때 그 경로를 돌려준다(.git 안은 제외). 없거나 여럿이면 None."""
    if not Path(root).is_dir():
        return None
    hits = [p for p in Path(root).rglob(name) if p.is_file() and ".git" not in p.relative_to(root).parts]
    return hits[0] if len(hits) == 1 else None


def code_ref_ok(root: Path, path: str, start: int, end: int | None, cache: dict[Path, int] | None = None) -> bool:
    """`경로:줄` 인용이 작업공간에 실제로 있는지(파일 존재, 줄 번호 범위 안) 확인한다."""
    cache = cache if cache is not None else {}
    try:
        target = safe_resolve(root, path)
    except PathEscape:
        return False
    if not target.is_file() and "/" not in path and "\\" not in path:
        # 설명 문장에서는 경로 없이 파일명만 쓰는 일이 많다. 작업공간에 그 이름의 파일이 하나뿐이면 그 파일로 본다(여러 개면 모호하므로 인정하지 않는다).
        found = _unique_by_name(root, path)
        if found is not None:
            target = found
    if not target.is_file():
        return False
    n = _line_count(target, cache)
    if start < 1 or start > n:
        return False
    return end is None or (start <= end <= n)


def check_text_citations(text: str, root: Path, rule_ids: set[str]) -> list[str]:
    """answer 본문에서 `파일:줄`·규칙 ID 인용을 찾아 존재하지 않는 것만 돌려준다(평가용)."""
    invalid: list[str] = []
    cache: dict[Path, int] = {}
    for m in _CODE_CITE.finditer(text or ""):
        path, a, b = m.group(1), int(m.group(2)), m.group(3)
        if not code_ref_ok(root, path, a, int(b) if b else None, cache):
            ref = m.group(0)
            if ref not in invalid:
                invalid.append(ref)
    for rid in _RULE_ID.findall(text or ""):
        if rid not in rule_ids and rid not in invalid:
            invalid.append(rid)
    return invalid


def verify_citations(report: ReviewReport, root: Path, rule_ids: set[str]) -> tuple[ReviewReport, list[str]]:
    """보고서 근거 중 존재하지 않는 인용을 떼어 낸다. 돌려주는 값은 (정리된 보고서, 뗀 인용 목록)."""
    cleaned = report.model_copy(deep=True)
    invalid: list[str] = []
    cache: dict[Path, int] = {}
    for f in cleaned.findings:
        keep = []
        for ev in f.evidence:
            ok = False
            if ev.kind == "doc":
                rid = ev.ref.split("#")[-1].strip().strip("`")
                ok = rid in rule_ids or ev.ref.strip().strip("`") in rule_ids  # 규칙 ID·제목 또는 `경로#제목` 전체
            else:
                m = _REF.match(ev.ref.strip())
                ok = bool(m) and code_ref_ok(root, m.group(1), int(m.group(2)), int(m.group(3)) if m.group(3) else None, cache)
            if ok:
                keep.append(ev)
            else:
                invalid.append(ev.ref)
        f.evidence = keep
        if not keep:
            f.detail = f"{f.detail} (근거 확인 불가: 인용한 파일·줄·문서를 검증하지 못해 근거를 뺐습니다.)"
    return cleaned, invalid
