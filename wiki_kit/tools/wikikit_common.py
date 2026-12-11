"""위키 키트 공통 기능: 설정 읽기, frontmatter·제목·섹션 파싱, git·gh 실행.

표준 라이브러리만 쓴다(Python 3.8+). 위키 레포의 `.wiki-kit/` 에 복사해서 쓰며, 위키 루트는 이 파일 위치(`.wiki-kit/` 의 부모)다.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

KIT_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = KIT_DIR.parent

DEFAULTS: Dict[str, Any] = {
    "source_repo": "",          # 소스 코드 레포 "owner/name" (gh 로 PR·비교를 조회할 때)
    "source_path": "",          # 소스 코드 로컬 체크아웃 경로(위키 루트 기준 상대 경로 가능). 있으면 근거 줄 검사·stale 판정에 쓴다
    "source_ref": "HEAD",       # 로컬 체크아웃에서 "현재 코드"로 볼 ref
    "source_branch": "main",    # gh 로 비교할 때의 기준 브랜치
    "gh_host": "",              # 사내 GitHub Enterprise 호스트(예: github.example.com). 비우면 gh 기본값
    "gh_command": ["gh"],       # gh 실행 명령(경로가 다르면 바꾼다)
    "exclude_files": ["readme.md", "index.md", "log.md", "claude.md", "agents.md"],
    "exclude_dirs": [".git", ".claude", ".wiki-kit", ".obsidian", ".trash", "node_modules", "raw", "assets"],
    "required_frontmatter": ["title", "tags", "status", "sources", "updated"],
    "status_values": ["draft", "verified", "stale"],
    "evidence_exempt_titles": ["개요", "요약", "관련 문서", "참고", "참고 자료", "변경 이력", "용어", "목차"],
    "speculation_words": ["것 같다", "것 같음", "것으로 보인다", "로 보임", "아마", "추정", "확인 필요", "예상된다", "듯하다"],
    "log_ops": ["sync-pr", "verify", "stale", "page", "format", "ingest", "query", "lint"],
    "log_file": "log.md",
    "index_file": "index.md",
    # wiki_coverage: 문서화 대상에서 뺄 소스 파일(정확한 파일, `/` 로 끝나는 폴더, `*` 글롭. 파일 이름만 맞춰도 된다)
    "coverage_exclude": ["tests/", "test/", "docs/", "*.md", ".*", "*.lock", "LICENSE*", "__init__.py"],
}

RULE_ID = re.compile(r"^((?:CR|FD)-[A-Z]{2,3}-\d{3})\s+(.*)$")
ID_LIKE = re.compile(r"^\[?([A-Za-z]{2,4})[-_]([A-Za-z]{2,4})[-_](\d{1,4})\]?(?=\s|$|[.:)\]])")
EVIDENCE = re.compile(r"^\s*[-*]\s*근거\s*:\s*(.*)$")
SPECULATION = re.compile(r"^\s*>\s*\[!추측\]")
FENCE = re.compile(r"^\s*(```|~~~)")
WIKILINK = re.compile(r"(?<!!)\[\[([^\[\]|#]+)(?:#[^\[\]|]*)?(?:\|([^\[\]]*))?\]\]")
LOG_LINE = re.compile(r"^## \[(\d{4}-\d{2}-\d{2})\] ([a-z][a-z-]*) \| (.+)$")


def utf8_console() -> None:
    """Windows cp949 콘솔에서도 한글 출력이 깨지지 않게 표준 출력을 UTF-8 로 바꾼다."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def load_config(root: Path) -> Dict[str, Any]:
    """`<위키>/.wiki-kit/config.json` 을 읽어 기본값과 합친다. 없으면 기본값."""
    cfg = dict(DEFAULTS)
    p = root / ".wiki-kit" / "config.json"
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        cfg.update({k: v for k, v in data.items() if not k.startswith("_")})
    return cfg


def source_dir(root: Path, cfg: Dict[str, Any]) -> Optional[Path]:
    """소스 코드 로컬 체크아웃 경로. 설정이 없거나 git 레포가 아니면 None."""
    raw = (cfg.get("source_path") or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    p = p if p.is_absolute() else (root / p)
    return p.resolve() if (p / ".git").exists() else None


# ── 실행 ────────────────────────────────────────────────────────


def run(cmd: List[str], cwd: Optional[Path] = None, env: Optional[Dict[str, str]] = None, check: bool = True,
        timeout: Optional[float] = None) -> str:
    """명령을 실행해 표준 출력을 UTF-8 문자열로 돌려준다. 실패하면 RuntimeError(표준 오류 앞부분 포함)."""
    full_env = dict(os.environ)
    full_env.update(env or {})
    full_env.setdefault("GIT_TERMINAL_PROMPT", "0")
    try:
        proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=full_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
    except FileNotFoundError:
        raise RuntimeError(f"명령을 찾지 못했습니다: {cmd[0]}")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{cmd[0]} 이 {timeout}초 안에 끝나지 않았습니다")
    out = proc.stdout.decode("utf-8", "replace")
    if check and proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"{' '.join(cmd[:3])} 실패(코드 {proc.returncode}): {err[:300]}")
    return out


def git(args: List[str], cwd: Path, check: bool = True, timeout: Optional[float] = None) -> str:
    """git 명령 실행."""
    return run(["git", "-c", "core.quotepath=false"] + args, cwd=cwd, check=check, timeout=timeout)


def gh(args: List[str], cfg: Dict[str, Any], timeout: Optional[float] = 120) -> str:
    """gh 명령 실행. 사내 GitHub Enterprise 는 설정의 gh_host 를 GH_HOST 로 넘긴다."""
    env = {"GH_HOST": cfg["gh_host"]} if cfg.get("gh_host") else {}
    cmd = list(cfg.get("gh_command") or ["gh"])
    return run(cmd + args, env=env, timeout=timeout)


# ── 파싱 ────────────────────────────────────────────────────────


_FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)


def parse_frontmatter(text: str) -> Tuple[Optional[Dict[str, Any]], int, List[str]]:
    """frontmatter 를 읽는다. 반환: (값 사전 또는 없으면 None, frontmatter 가 차지한 줄 수, 형식 오류 목록).

    지원 형식(YAML 의 단순한 부분): `키: 값`, `키: [가, 나]`, `키:` 다음 줄들의 `- 항목`.
    목록 값은 문자열 리스트, 그 밖은 문자열이다(따옴표는 벗긴다).
    """
    m = _FRONT.match(text)
    if not m:
        return None, 0, []
    data: Dict[str, Any] = {}
    errors: List[str] = []
    cur = ""
    for i, line in enumerate(m.group(1).splitlines(), 2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        kv = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        item = re.match(r"^\s+-\s+(.*)$", line) or re.match(r"^-\s+(.*)$", line)
        if kv:
            cur = kv.group(1)
            val = kv.group(2).strip()
            if val.startswith("[") and val.endswith("]"):
                data[cur] = [_unquote(x) for x in val[1:-1].split(",") if x.strip()]
            elif val == "":
                data[cur] = []
            else:
                data[cur] = _unquote(val)
        elif item and cur and isinstance(data.get(cur), list):
            data[cur].append(_unquote(item.group(1)))
        else:
            errors.append(f"frontmatter {i}번째 줄을 읽지 못했습니다: `{line.strip()[:40]}`")
    return data, text[: m.end()].count("\n"), errors


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    return s


def headings(text: str) -> List[Tuple[int, int, str]]:
    """제목 줄 [(줄 번호(0부터), `#` 개수, 제목)]. frontmatter·코드 블록 안은 제외."""
    _, fm_lines, _ = parse_frontmatter(text)
    out: List[Tuple[int, int, str]] = []
    in_fence = False
    for i, line in enumerate(text.splitlines()):
        if i < fm_lines:
            continue
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        h = None if in_fence else re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if h:
            out.append((i, len(h.group(1)), h.group(2)))
    return out


def sections(text: str) -> List[Dict[str, Any]]:
    """`##` 섹션 목록: {"line"(0부터), "title", "id", "lines": [본문 줄(하위 `###` 포함)]}."""
    lines = text.splitlines()
    heads = headings(text)
    h2 = [(ln, t) for ln, lv, t in heads if lv == 2]
    out = []
    for ln, title in h2:
        nxt = next((x for x, lv, _ in heads if x > ln and lv <= 2), len(lines))
        m = RULE_ID.match(title.strip())
        out.append({"line": ln, "title": (m.group(2) if m else title).strip(), "id": m.group(1) if m else "",
                    "raw_title": title.strip(), "lines": lines[ln + 1:nxt]})
    return out


def is_page(rel: str, cfg: Dict[str, Any]) -> bool:
    """위키 루트 기준 경로가 점검 대상 페이지(.md, 제외 파일·폴더 아님)인지."""
    parts = rel.replace("\\", "/").split("/")
    if not parts[-1].lower().endswith(".md"):
        return False
    if parts[-1].lower() in {x.lower() for x in cfg["exclude_files"]}:
        return False
    ex = {x.lower() for x in cfg["exclude_dirs"]}
    return not any(p.lower() in ex for p in parts[:-1])


def list_pages(root: Path, cfg: Dict[str, Any]) -> List[str]:
    """위키의 모든 페이지(위키 루트 기준 경로, `/` 구분)."""
    out = []
    for p in sorted(root.rglob("*.md")):
        rel = p.relative_to(root).as_posix()
        if is_page(rel, cfg):
            out.append(rel)
    return out


def source_matches(changed_file: str, sources: List[str]) -> bool:
    """바뀐 소스 파일이 페이지의 sources 항목(정확한 파일, `/` 로 끝나는 폴더, `*` 글롭) 중 하나에 해당하는지."""
    f = changed_file.strip("/")
    for s in sources:
        s = s.strip().strip("`")
        if not s:
            continue
        if s.endswith("/") and f.startswith(s.strip("/") + "/"):
            return True
        if any(ch in s for ch in "*?[") and fnmatch.fnmatch(f, s.strip("/")):
            return True
        if f == s.strip("/"):
            return True
    return False


def read_text(p: Path) -> str:
    """UTF-8(BOM 허용)로 읽는다. UTF-8 이 아니면 UnicodeDecodeError."""
    return p.read_bytes().decode("utf-8-sig")
