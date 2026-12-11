"""`question` 문자열 파싱과 통합 diff 파서·적용기(순수 파이썬, 외부 `patch`·`git apply` 불필요).

프론트가 만드는 diff 는 `new file mode`·`deleted file mode` 줄이 없을 수 있어서(`--- /dev/null` 로 판별)
`git apply` 대신 직접 적용한다. 읽기만 하는 작업공간 사본에 쓰며 사용자의 작업 폴더는 건드리지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from src.guards import PathEscape, safe_resolve
from src.core.schemas import ParsedRequest

_SHA = re.compile(r"^[0-9a-fA-F]{7,40}$")
_HEADER = re.compile(r"^(repo_url|head_sha|branch|author_mail|author_name)\s*:\s*(.*)$", re.I)
_HEADER_FIELDS = {"repo_url": "repo_url", "head_sha": "head_sha", "branch": "branch", "author_mail": "author_mail", "author_name": "author_name"}
_DIFF_GIT = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


# ── question 파싱 ────────────────────────────────────────────────


def parse_question(question: str) -> ParsedRequest:
    """"메타 헤더(repo_url:, head_sha: 필수 / branch:, author_mail:, author_name: 선택) + 빈 줄 + diff" 형식의 `question` 을 나눈다.

    헤더가 없으면 일반 질문으로 본다(단, `diff --git` 로 시작하면 헤더 없는 diff 로 본다).
    """
    text = (question or "").replace("\r\n", "\n").replace("\r", "\n")
    req = ParsedRequest()
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = _HEADER.match(lines[i].strip())
        if not m:
            break
        key, value = m.group(1).lower(), m.group(2).strip()
        setattr(req, _HEADER_FIELDS[key], value[:200])  # 선택 줄(branch·author_*)은 접속 로그용 참고 정보이며 길이를 제한한다
        req.has_header = True
        i += 1
    if req.has_header:
        while i < len(lines) and lines[i].strip() == "":
            i += 1
        req.diff = "\n".join(lines[i:]).strip("\n")
    elif text.lstrip().startswith(("diff --git", "--- ")):
        req.diff = text.strip("\n")
        req.warnings.append("메타 헤더(repo_url, head_sha)가 없는 diff 입니다.")
    if req.head_sha and not _SHA.match(req.head_sha):
        req.warnings.append(f"head_sha 형식이 올바르지 않습니다: {req.head_sha[:60]}")
    if req.diff:
        req.diff += "\n"
    return req


# ── diff 파싱 ───────────────────────────────────────────────────


@dataclass
class Hunk:
    """통합 diff 의 hunk 하나. `lines` 는 (표시자, 텍스트)이며 표시자는 ' ' '-' '+'."""

    old_start: int
    old_len: int
    new_start: int
    new_len: int
    lines: list[tuple[str, str]] = field(default_factory=list)
    no_newline_at_end: bool = False  # `\ No newline at end of file` 이 새 쪽 마지막 줄에 붙음


@dataclass
class FileDiff:
    """파일 하나의 변경."""

    old_path: str
    new_path: str
    status: str = "modify"  # modify | add | delete | rename | binary
    hunks: list[Hunk] = field(default_factory=list)
    binary: bool = False
    raw: str = ""  # 이 파일에 해당하는 diff 원문(리뷰 프롬프트용)

    @property
    def path(self) -> str:
        """대표 경로(삭제면 옛 경로, 그 밖에는 새 경로)."""
        return self.old_path if self.status == "delete" else self.new_path

    @property
    def added(self) -> int:
        return sum(1 for h in self.hunks for k, _ in h.lines if k == "+")

    @property
    def removed(self) -> int:
        return sum(1 for h in self.hunks for k, _ in h.lines if k == "-")


def _strip_prefix(p: str) -> str:
    p = p.strip().split("\t")[0]
    if p == "/dev/null":
        return p
    return p[2:] if p[:2] in ("a/", "b/") else p


def parse_diff(text: str) -> tuple[list[FileDiff], list[str]]:
    """통합 diff 텍스트를 파일별로 나눈다. 돌려주는 값은 (파일 목록, 경고)."""
    warnings: list[str] = []
    files: list[FileDiff] = []
    lines = (text or "").replace("\r\n", "\n").split("\n")
    cur: FileDiff | None = None
    start = 0
    i, n = 0, len(lines)

    def finish() -> None:
        nonlocal cur
        if cur is not None:
            cur.raw = "\n".join(lines[start:i]).rstrip("\n") + "\n"
            if cur.old_path == "/dev/null":
                cur.status = "add"
            elif cur.new_path == "/dev/null":
                cur.status = "delete"
            elif cur.binary:
                cur.status = "binary"
            elif cur.old_path != cur.new_path and cur.status == "modify":
                cur.status = "rename"
            files.append(cur)
        cur = None

    while i < n:
        line = lines[i]
        m = _DIFF_GIT.match(line)
        if m:
            finish()
            start = i
            cur = FileDiff(old_path=m.group(1), new_path=m.group(2))
            i += 1
            continue
        if cur is None and line.startswith("--- "):
            start = i
            cur = FileDiff(old_path=_strip_prefix(line[4:]), new_path="")
        if cur is None:
            i += 1
            continue
        if line.startswith("new file mode"):
            cur.old_path = "/dev/null"
        elif line.startswith("deleted file mode"):
            cur.new_path = "/dev/null"
        elif line.startswith("rename from "):
            cur.old_path = line[len("rename from "):].strip()
        elif line.startswith("rename to "):
            cur.new_path = line[len("rename to "):].strip()
        elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            cur.binary = True
            bm = re.match(r"Binary files (.+) and (.+) differ", line)
            if bm:
                cur.old_path, cur.new_path = _strip_prefix(bm.group(1)), _strip_prefix(bm.group(2))
        elif line.startswith("--- "):
            cur.old_path = _strip_prefix(line[4:])
        elif line.startswith("+++ "):
            cur.new_path = _strip_prefix(line[4:])
        else:
            hm = _HUNK.match(line)
            if hm:
                hunk = Hunk(
                    old_start=int(hm.group(1)),
                    old_len=int(hm.group(2)) if hm.group(2) is not None else 1,
                    new_start=int(hm.group(3)),
                    new_len=int(hm.group(4)) if hm.group(4) is not None else 1,
                )
                need_old, need_new = hunk.old_len, hunk.new_len
                i += 1
                while i < n and (need_old > 0 or need_new > 0):
                    body = lines[i]
                    if body.startswith("\\"):
                        if hunk.lines and hunk.lines[-1][0] in ("+", " "):
                            hunk.no_newline_at_end = True
                        i += 1
                        continue
                    kind = body[:1] if body else " "
                    text_part = body[1:] if body else ""
                    if kind == " ":
                        need_old -= 1
                        need_new -= 1
                    elif kind == "-":
                        need_old -= 1
                    elif kind == "+":
                        need_new -= 1
                    else:
                        warnings.append(f"{cur.path or cur.new_path}: hunk 본문 형식 오류(줄 {i + 1})")
                        break
                    hunk.lines.append((kind, text_part))
                    i += 1
                while i < n and lines[i].startswith("\\"):
                    if hunk.lines and hunk.lines[-1][0] in ("+", " "):
                        hunk.no_newline_at_end = True
                    i += 1
                if need_old != 0 or need_new != 0:
                    warnings.append(f"{cur.path or cur.new_path}: hunk 줄 수가 헤더와 맞지 않습니다")
                cur.hunks.append(hunk)
                continue
        i += 1
    finish()
    return files, warnings


# ── diff 적용 ───────────────────────────────────────────────────


@dataclass
class AppliedFile:
    """적용 결과 한 건(리뷰 대상 파일 목록으로도 쓴다)."""

    path: str
    status: str
    added: int
    removed: int
    ok: bool = True


@dataclass
class ApplyResult:
    files: list[AppliedFile] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _split_lines(raw: bytes) -> tuple[list[str], bool, str]:
    """바이트를 (줄 목록, 끝 줄바꿈 유무, 줄바꿈 문자)로 나눈다."""
    text = raw.decode("utf-8")
    eol = "\r\n" if "\r\n" in text else "\n"
    ends_nl = text.endswith("\n")
    parts = text.split("\n")
    if ends_nl:
        parts = parts[:-1]
    return [p.rstrip("\r") for p in parts], ends_nl, eol


def _find_hunk_pos(src: list[str], hunk: Hunk, expect: int) -> int | None:
    """hunk 의 기존 쪽(문맥+삭제) 줄이 놓인 위치를 찾는다. 기대 위치에서 가까운 일치를 고른다."""
    old = [t for k, t in hunk.lines if k in (" ", "-")]
    if not old:
        return max(0, min(expect, len(src)))

    def ok(pos: int) -> bool:
        return 0 <= pos <= len(src) - len(old) and all(src[pos + j] == old[j] for j in range(len(old)))

    if ok(expect):
        return expect
    for delta in range(1, len(src) + 1):
        for pos in (expect - delta, expect + delta):
            if ok(pos):
                return pos
    return None


def _apply_hunks(src: list[str], hunks: list[Hunk]) -> tuple[list[str], str | None]:
    """줄 목록에 hunk 들을 순서대로 적용한다. 실패하면 (원본, 사유)."""
    out = list(src)
    offset = 0
    for idx, h in enumerate(hunks, 1):
        expect = (h.old_start if h.old_len == 0 else h.old_start - 1) + offset
        pos = _find_hunk_pos(out, h, expect)
        if pos is None:
            return src, f"{idx}번째 hunk 의 문맥이 작업공간 파일과 맞지 않습니다"
        old_len = sum(1 for k, _ in h.lines if k in (" ", "-"))
        new_lines = [t for k, t in h.lines if k in (" ", "+")]
        out[pos : pos + old_len] = new_lines
        offset += len(new_lines) - old_len + (pos - expect)
    return out, None


def apply_diff(root: Path, files: list[FileDiff]) -> ApplyResult:
    """파싱한 diff 를 `root` 아래 파일에 적용한다. 실패한 파일은 경고만 남기고 건너뛴다."""
    res = ApplyResult()
    for fd in files:
        label = fd.path
        try:
            if fd.status == "binary" or fd.binary:
                res.warnings.append(f"바이너리 변경은 diff 에 내용이 없어 작업공간에 반영하지 못했습니다: {label}")
                res.files.append(AppliedFile(label, "binary", 0, 0, ok=False))
                continue
            if fd.status == "add":
                target = safe_resolve(root, fd.new_path)
                lines = [t for h in fd.hunks for k, t in h.lines if k == "+"]
                target.parent.mkdir(parents=True, exist_ok=True)
                no_nl = bool(fd.hunks) and fd.hunks[-1].no_newline_at_end
                body = "\n".join(lines) + ("" if (no_nl or not lines) else "\n")
                if target.exists():
                    res.warnings.append(f"이미 있는 파일을 새 파일로 덮어썼습니다: {label}")
                target.write_bytes(body.encode("utf-8"))
            elif fd.status == "delete":
                target = safe_resolve(root, fd.old_path)
                if target.is_file():
                    target.unlink()
                else:
                    res.warnings.append(f"삭제할 파일이 작업공간에 없습니다: {label}")
                    res.files.append(AppliedFile(label, "delete", 0, fd.removed, ok=False))
                    continue
            else:  # modify | rename
                src_path = safe_resolve(root, fd.old_path)
                dst_path = safe_resolve(root, fd.new_path)
                if not src_path.is_file():
                    res.warnings.append(f"수정할 파일이 작업공간에 없습니다: {fd.old_path}")
                    res.files.append(AppliedFile(label, fd.status, fd.added, fd.removed, ok=False))
                    continue
                lines, ends_nl, eol = _split_lines(src_path.read_bytes())
                if fd.hunks:
                    new_lines, err = _apply_hunks(lines, fd.hunks)
                    if err:
                        res.warnings.append(f"{label}: {err}")
                        res.files.append(AppliedFile(label, fd.status, fd.added, fd.removed, ok=False))
                        continue
                    ends_nl = not fd.hunks[-1].no_newline_at_end if _touches_end(fd.hunks[-1], len(lines)) else ends_nl
                else:
                    new_lines = lines
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                body = eol.join(new_lines) + (eol if (ends_nl and new_lines) else "")
                dst_path.write_bytes(body.encode("utf-8"))
                if fd.status == "rename" and src_path != dst_path:
                    src_path.unlink()
            res.files.append(AppliedFile(label, fd.status, fd.added, fd.removed))
        except PathEscape as e:
            res.warnings.append(f"{label}: 허용되지 않는 경로라 건너뜁니다({e})")
            res.files.append(AppliedFile(label, fd.status, fd.added, fd.removed, ok=False))
        except UnicodeDecodeError:
            res.warnings.append(f"{label}: UTF-8 이 아닌 파일이라 적용하지 못했습니다")
            res.files.append(AppliedFile(label, fd.status, fd.added, fd.removed, ok=False))
        except OSError as e:  # 폴더와 같은 이름의 파일, 이 서버 OS 에서 쓸 수 없는 파일 이름(Windows 의 `?`·`*` 등) 등: 그 파일만 건너뛴다
            res.warnings.append(f"{label}: 서버 작업공간에 쓸 수 없는 경로라 건너뜁니다({type(e).__name__})")
            res.files.append(AppliedFile(label, fd.status, fd.added, fd.removed, ok=False))
    return res


def _touches_end(h: Hunk, src_len: int) -> bool:
    """hunk 가 파일의 마지막 줄을 포함하는지(끝 줄바꿈 유무를 갱신할지 판단)."""
    old = sum(1 for k, _ in h.lines if k in (" ", "-"))
    start = h.old_start if h.old_len == 0 else h.old_start - 1
    return start + old >= src_len
