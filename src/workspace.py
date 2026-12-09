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
from dataclasses import dataclass, field
from pathlib import Path

from src.diffs import AppliedFile, apply_diff, parse_diff
from src.guards import mask_secrets
from src.schemas import ParsedRequest
from src.settings import WORKSPACE_ROOT, Settings, get_settings

_FULL_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
_GITHUB_URL = re.compile(r"^https://github\.com/[\w.\-]+/[\w.\-]+?(?:\.git)?/?$")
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


def _git_env(token: str = "") -> dict[str, str]:
    """git 실행 환경. 자격 증명 도우미를 끄고, 토큰은 extraheader 환경 변수로만 넘긴다."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    # autocrlf=false: Git for Windows 의 전역 설정이 archive 결과를 CRLF 로 바꾸지 않게 한다(HEAD blob 그대로).
    cfg = [("credential.helper", ""), ("core.autocrlf", "false"), ("core.eol", "lf")]
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        cfg.append(("http.https://github.com/.extraheader", f"AUTHORIZATION: basic {basic}"))
    env["GIT_CONFIG_COUNT"] = str(len(cfg))
    for i, (k, v) in enumerate(cfg):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v
    return env


def _scrub(text: str, token: str) -> str:
    """git 출력에서 토큰·비밀 값을 가린다."""
    secrets = [token] if token else []
    if token:
        secrets.append(base64.b64encode(f"x-access-token:{token}".encode()).decode())
    return mask_secrets(text or "", secrets)[0]


def _run_git(args: list[str], cwd: Path, token: str = "") -> str:
    """git 을 실행하고 stdout 을 돌려준다. 실패하면 마스킹한 stderr 와 함께 WorkspaceError."""
    try:
        p = subprocess.run(
            ["git", *args], cwd=cwd, env=_git_env(token), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_SEC,
        )
    except FileNotFoundError as e:
        raise WorkspaceError("서버에 git 이 설치되어 있지 않아 코드를 가져올 수 없습니다.") from e
    except subprocess.TimeoutExpired as e:
        raise WorkspaceError("코드를 가져오는 데 시간이 너무 오래 걸려 중단했습니다.", "git timeout") from e
    if p.returncode != 0:
        raise GitCommandError(_scrub((p.stderr or p.stdout).strip(), token))
    return p.stdout


def _not_fetchable(sha: str, detail: str) -> WorkspaceError:
    return WorkspaceError(
        f"head_sha `{sha[:12]}` 커밋을 서버가 가져오지 못했습니다. push 되지 않았거나 서버가 접근할 수 없는 커밋일 수 있습니다. "
        "먼저 커밋을 push 한 뒤 다시 요청해 주세요. 근거 없이 추측해 리뷰하지 않습니다.",
        detail,
    )


def _extract_archive(gitdir: Path, sha: str, dest: Path) -> None:
    """`git archive` 를 tar 로 읽어 dest 에 푼다(링크·상위 경로는 건너뜀)."""
    dest.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        ["git", "archive", "--format=tar", sha], cwd=gitdir, env=_git_env(),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None
    try:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
            for member in tar:
                if not (member.isfile() or member.isdir()):
                    continue
                tar.extract(member, dest, filter="data")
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
    else:
        source, token = "github", s.github_read_token
        remote = (req.repo_url or "").strip()
        if not _GITHUB_URL.match(remote):
            raise WorkspaceError("repo_url 은 `https://github.com/<소유자>/<레포>` 형식의 GitHub 주소여야 합니다.")
        if not token:
            raise WorkspaceError("서버에 GitHub 읽기 토큰이 설정되어 있지 않아 비공개 레포를 가져올 수 없습니다. 서버 설정을 확인해 주세요.")

    base = (base_dir or WORKSPACE_ROOT) / uuid.uuid4().hex
    gitdir, root = base / "git", base / "src"
    ws = Workspace(root=root, head_sha=sha, source=source, _base=base)
    try:
        gitdir.mkdir(parents=True)
        try:
            _run_git(["init", "-q"], gitdir)
        except GitCommandError as e:
            raise WorkspaceError("서버가 작업공간을 만들지 못했습니다.", e.detail) from None
        fetch = ["fetch", "-q"] + (["--depth", "1"] if source == "github" else []) + [remote, sha]
        try:
            _run_git(fetch, gitdir, token)
            _extract_archive(gitdir, sha, root)
        except GitCommandError as e:
            raise _not_fetchable(sha, e.detail) from None
        shutil.rmtree(gitdir, onexc=_force_remove)  # git 객체는 더 필요 없다

        files, parse_warnings = parse_diff(req.diff)
        applied = apply_diff(root, files)
        ws.files = applied.files
        ws.warnings = parse_warnings + applied.warnings
        return ws
    except BaseException:
        ws.cleanup()
        raise
