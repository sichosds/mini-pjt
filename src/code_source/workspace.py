"""읽기 전용 전용 작업공간: head_sha 를 가져와(GitHub 또는 로컬 폴더·bundle) diff 를 덮어쓴다.

작업공간은 요청마다 새로 만들고 끝나면 지운다. `.git` 은 두지 않아서 도구가 git 객체를 읽을 수 없다.
토큰은 명령줄이 아니라 환경 변수로만 git 에 넘기고, 예외·로그에는 마스킹한 문자열만 남긴다.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import stat
import subprocess
import tarfile
import uuid
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from pathlib import Path

from src.code_source.diffs import AppliedFile, apply_diff, parse_diff
from src.guards import mask_secrets
from src.core.schemas import ParsedRequest
from src.core.settings import Settings, get_settings

_FULL_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
_REPO_PATH = re.compile(r"^/[\w.\-]+(?:/[\w.\-]+)+?(?:\.git)?/?$")  # /소유자/레포 (GitLab 하위 그룹처럼 더 깊어도 된다)
_SCP_URL = re.compile(r"^(?:[\w.\-]+@)?([\w.\-]+):(?!//)([\w.\-]+(?:/[\w.\-]+)+?)(?:\.git)?/?$")  # git@host:소유자/레포.git
GIT_TIMEOUT_SEC = 180


class WorkspaceError(Exception):
    """작업공간을 만들 수 없을 때의 사용자 안내 메시지(비밀 값 없음). 추측 리뷰 대신 이 안내를 답한다."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail  # trace 용(마스킹됨)


class GitCommandError(Exception):
    """git 명령이 실패했다는 내부 신호. `detail` 은 마스킹한 stderr 다."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass
class Workspace:
    """준비된 작업공간. `with` 로 쓰면 끝날 때 지워진다."""

    root: Path  # 파일이 놓인 폴더(여기가 도구의 기준 경로)
    head_sha: str
    source: str  # "local" | "github"
    files: list[AppliedFile] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    _base: Path | None = None

    def cleanup(self) -> None:
        """작업공간 전체를 지운다(Windows 읽기 전용 파일 포함)."""
        if self._base and self._base.exists():
            shutil.rmtree(self._base, onexc=_force_remove)

    def __enter__(self) -> "Workspace":
        return self

    def __exit__(self, *exc: object) -> None:
        self.cleanup()


def _force_remove(func, path, _exc) -> None:  # type: ignore[no-untyped-def]
    """rmtree 가 읽기 전용 파일에서 실패하면 권한을 풀고 다시 지운다."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def normalize_repo_url(raw: str, s: Settings) -> tuple[str, str]:
    """`repo_url` 을 검사해 (https 주소, 호스트)를 돌려준다. 허용 호스트(`GIT_ALLOWED_HOSTS`)가 아니면 WorkspaceError.

    서버 토큰은 이 호스트에만 보낸다. 요청이 준 주소로 토큰이 새 나가지 않게 하는 장치다(정책 6).
    scp 형식(`git@host:소유자/레포.git`)과 `ssh://` 형식은 허용 호스트일 때 https 로 바꾼다.
    """
    text = (raw or "").strip()
    allowed = ", ".join(s.git_allowed_hosts)
    scheme = "https"
    m = _SCP_URL.match(text) if "://" not in text else None
    if m:
        host, path = m.group(1).lower(), "/" + m.group(2)
    else:
        try:
            u = urlsplit(text)
        except ValueError:
            u = None
        if u is None or u.scheme not in ("https", "http", "ssh") or not u.hostname:
            raise WorkspaceError(f"repo_url 은 `https://<git 호스트>/<소유자>/<레포>` 형식이어야 합니다(허용 호스트: {allowed}).")
        scheme = "http" if u.scheme == "http" else "https"
        host, path = u.hostname.lower(), u.path
        if u.username and u.scheme != "ssh":  # https://user:token@host/... 처럼 자격 증명이 든 주소는 받지 않는다
            raise WorkspaceError("repo_url 에 사용자 이름·토큰이 들어 있습니다. 자격 증명이 없는 주소를 보내 주세요.")
        if u.port and u.scheme != "ssh":
            host = f"{host}:{u.port}"
    bare_host = host.split(":")[0]
    if bare_host not in s.git_allowed_hosts and host not in s.git_allowed_hosts:
        raise WorkspaceError(f"허용되지 않은 git 호스트입니다(`{bare_host}`). 서버에 설정된 호스트({allowed})의 레포만 리뷰할 수 있습니다.")
    if scheme == "http" and not s.git_allow_http:
        raise WorkspaceError("http 주소는 허용되지 않습니다. https 주소를 쓰거나 서버 설정(GIT_ALLOW_HTTP)을 확인해 주세요.")
    if not _REPO_PATH.match(path):
        raise WorkspaceError(f"repo_url 은 `{scheme}://{host}/<소유자>/<레포>` 형식이어야 합니다.")
    return f"{scheme}://{host}{path.rstrip('/')}", host


def _auth_header(s: Settings, token: str) -> str:
    """`GIT_AUTH_MODE` 에 맞는 Authorization 헤더 값. 토큰이 없거나 `none` 이면 빈 문자열."""
    if not token or s.git_auth_mode == "none":
        return ""
    if s.git_auth_mode == "bearer":
        return f"AUTHORIZATION: bearer {token}"
    basic = base64.b64encode(f"{s.git_auth_user}:{token}".encode()).decode()
    return f"AUTHORIZATION: basic {basic}"


def _git_env(token: str = "", settings: Settings | None = None, host: str = "") -> dict[str, str]:
    """git 실행 환경. 자격 증명 도우미를 끄고, 토큰은 extraheader 환경 변수로만 넘긴다(허용 호스트 한 곳에만)."""
    s = settings or get_settings()
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    # autocrlf=false: Git for Windows 의 전역 설정이 archive 결과를 CRLF 로 바꾸지 않게 한다(HEAD blob 그대로).
    cfg = [("credential.helper", ""), ("core.autocrlf", "false"), ("core.eol", "lf")]
    if s.tls_ca_bundle:
        cfg.append(("http.sslCAInfo", s.tls_ca_bundle))
    if not s.tls_verify:
        cfg.append(("http.sslVerify", "false"))
    header = _auth_header(s, token)
    if header and host:
        cfg.append((f"http.https://{host}/.extraheader", header))
        if s.git_allow_http:
            cfg.append((f"http.http://{host}/.extraheader", header))
    env["GIT_CONFIG_COUNT"] = str(len(cfg))
    for i, (k, v) in enumerate(cfg):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v
    return env


def _scrub(text: str, token: str, user: str = "x-access-token") -> str:
    """git 출력에서 토큰·비밀 값을 가린다."""
    secrets = [token] if token else []
    if token:
        secrets.append(base64.b64encode(f"{user}:{token}".encode()).decode())
        if user != "x-access-token":
            secrets.append(base64.b64encode(f"x-access-token:{token}".encode()).decode())
    return mask_secrets(text or "", secrets)[0]


def _run_git(args: list[str], cwd: Path, token: str = "", settings: Settings | None = None, host: str = "") -> str:
    """git 을 실행하고 stdout 을 돌려준다. 실패하면 마스킹한 stderr 와 함께 WorkspaceError."""
    s = settings or get_settings()
    try:
        p = subprocess.run(
            ["git", *args], cwd=cwd, env=_git_env(token, s, host), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_SEC,
        )
    except FileNotFoundError as e:
        raise WorkspaceError("서버에 git 이 설치되어 있지 않아 코드를 가져올 수 없습니다.") from e
    except subprocess.TimeoutExpired as e:
        raise WorkspaceError("코드를 가져오는 데 시간이 너무 오래 걸려 중단했습니다.", "git timeout") from e
    if p.returncode != 0:
        raise GitCommandError(_scrub((p.stderr or p.stdout).strip(), token, s.git_auth_user))
    return p.stdout


def _not_fetchable(sha: str, detail: str) -> WorkspaceError:
    return WorkspaceError(
        f"head_sha `{sha[:12]}` 커밋을 서버가 가져오지 못했습니다. push 되지 않았거나 서버가 접근할 수 없는 커밋일 수 있습니다. "
        "먼저 커밋을 push 한 뒤 다시 요청해 주세요. 근거 없이 추측해 리뷰하지 않습니다.",
        detail,
    )


def _extract_archive(gitdir: Path, sha: str, dest: Path, settings: Settings | None = None) -> list[str]:
    """`git archive` 를 tar 로 읽어 dest 에 푼다(링크·상위 경로는 건너뜀). 이 OS 에서 쓸 수 없어 건너뛴 경로를 돌려준다."""
    skipped: list[str] = []
    dest.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        ["git", "archive", "--format=tar", sha], cwd=gitdir, env=_git_env("", settings),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None
    try:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
            for member in tar:
                if not (member.isfile() or member.isdir()):
                    continue
                try:
                    tar.extract(member, dest, filter="data")
                except (OSError, tarfile.FilterError):  # Windows 에서 쓸 수 없는 이름(`?`·`:` 등) 등: 그 파일만 건너뛴다
                    skipped.append(member.name)
    finally:
        proc.stdout.close()
        err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        if proc.stderr:
            proc.stderr.close()
        if proc.wait() != 0:
            raise GitCommandError(_scrub(err.strip(), ""))


def prepare_workspace(req: ParsedRequest, settings: Settings | None = None, base_dir: Path | None = None) -> Workspace:
    """head_sha 를 가져와 작업공간을 만들고 diff 를 적용한다. 못 가져오면 WorkspaceError."""
    s = settings or get_settings()
    sha = (req.head_sha or "").strip()
    if not sha:
        raise WorkspaceError(
            "head_sha 가 요청에 없어 어느 시점의 코드인지 알 수 없습니다. 폴더에서 `.git/HEAD` 를 읽을 수 있는 "
            "git 저장소를 선택했는지 확인해 주세요. 근거 없이 추측해 리뷰하지 않습니다."
        )
    if not _FULL_SHA.match(sha):
        raise WorkspaceError(f"head_sha 는 40자리 전체 커밋 해시여야 합니다(받은 값: `{sha[:20]}`).")

    if s.repo_local_path:
        source, remote, token = "local", s.repo_local_path, ""
        if not Path(remote).exists():
            raise WorkspaceError("서버에 설정된 로컬 레포 경로를 찾을 수 없습니다. 서버 설정을 확인해 주세요.")
        host = ""
    else:
        source, token = "github", s.github_read_token
        remote, host = normalize_repo_url(req.repo_url, s)
        if not token and s.git_auth_mode != "none":
            raise WorkspaceError("서버에 git 읽기 토큰이 설정되어 있지 않아 비공개 레포를 가져올 수 없습니다. 서버 설정(GIT_TOKEN)을 확인해 주세요.")

    base = (base_dir or Path(s.workspace_dir)) / uuid.uuid4().hex
    gitdir, root = base / "git", base / "src"
    ws = Workspace(root=root, head_sha=sha, source=source, _base=base)
    try:
        gitdir.mkdir(parents=True)
        try:
            _run_git(["init", "-q"], gitdir, settings=s)
        except GitCommandError as e:
            raise WorkspaceError("서버가 작업공간을 만들지 못했습니다.", e.detail) from None
        fetch = ["fetch", "-q"] + (["--depth", "1"] if source == "github" else []) + [remote, sha]
        try:
            _run_git(fetch, gitdir, token, s, host)
            skipped = _extract_archive(gitdir, sha, root, s)
        except GitCommandError as e:
            raise _not_fetchable(sha, e.detail) from None
        shutil.rmtree(gitdir, onexc=_force_remove)  # git 객체는 더 필요 없다

        files, parse_warnings = parse_diff(req.diff)
        applied = apply_diff(root, files)
        ws.files = applied.files
        ws.warnings = parse_warnings + applied.warnings
        if skipped:
            shown = ", ".join(skipped[:5]) + (" 외" if len(skipped) > 5 else "")
            ws.warnings.append(f"HEAD 의 파일 {len(skipped)}개는 서버에서 쓸 수 없는 이름이라 작업공간에 넣지 못했습니다: {shown}")
        return ws
    except BaseException:
        ws.cleanup()
        raise
