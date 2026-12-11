"""시연용 폴더 만들기: 번들에서 제품 레포를 복원하고 시나리오 변경을 커밋 없이 작업 트리에만 적용한다.

화면(프론트)에서 이 폴더를 고르면 HEAD 와 비교해 시나리오 diff 와 같은 변경이 잡힌다.
외부 레포·토큰이 필요 없다. 교육용 더미 데이터입니다.

사용:
    python demo/make_demo_repo.py --list          시나리오 목록
    python demo/make_demo_repo.py S01             demo/work 에 S01 변경을 적용한 폴더 만들기
    python demo/make_demo_repo.py S04 --force     이미 만든 폴더를 지우고 다시 만들기
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.code_source.diffs import apply_diff, parse_diff  # noqa: E402

BUNDLE = ROOT / "data" / "leave-approval-api.bundle"
SCN_DIR = ROOT / "evaluation" / "scenarios"
DEMO_MAIL = "demo.user@example.invalid"
DEMO_NAME = "시연 사용자"


def _git(args: list[str], cwd: Path | None = None) -> str:
    """git 을 실행해 표준 출력을 돌려준다. 실패하면 메시지와 함께 종료한다."""
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if proc.returncode != 0:
        sys.exit(f"git {' '.join(args[:2])} 실패: {proc.stderr.strip()}")
    return proc.stdout.rstrip()  # 앞 공백은 git status 의 열 표시라 남긴다


def _force_remove(func, path, _exc) -> None:  # type: ignore[no-untyped-def]
    """Windows 에서 읽기 전용인 .git 파일을 지울 수 있게 권한을 풀고 다시 시도한다."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def load_scenarios() -> dict:
    """시나리오 메타(scenarios.json)를 읽는다."""
    return json.loads((SCN_DIR / "scenarios.json").read_text(encoding="utf-8"))


def print_list(meta: dict) -> None:
    """시연에 쓸 수 있는 시나리오(diff 파일이 있는 것)를 보여 준다."""
    for sc in meta["scenarios"]:
        mark = "" if sc.get("diff_file") else "  (diff 없음: 시연 불가)"
        print(f"{sc['id']}  [{sc['category']}]  {sc['title']}{mark}")


def make_demo(scenario_id: str, out: Path, force: bool) -> int:
    """번들 복원 → 시나리오 diff 를 작업 트리에 적용. 성공하면 0 을 돌려준다."""
    meta = load_scenarios()
    sc = next((s for s in meta["scenarios"] if s["id"].lower() == scenario_id.lower()), None)
    if sc is None:
        sys.exit(f"알 수 없는 시나리오입니다: {scenario_id} (--list 로 확인)")
    if not sc.get("diff_file"):
        sys.exit(f"{sc['id']} 는 diff 파일이 없는 문항이라 시연용 폴더를 만들 수 없습니다.")
    if not BUNDLE.is_file():
        sys.exit(f"번들이 없습니다: {BUNDLE}")

    out = out.resolve()
    if out.exists():
        if not force:
            sys.exit(f"이미 있습니다: {out}\n다시 만들려면 --force 를 붙이세요(이 폴더만 지웁니다).")
        if DEMO_DIR not in out.parents:  # 실수로 다른 폴더를 지우지 않도록 demo/ 아래만 허용
            sys.exit(f"--force 는 demo/ 아래 폴더만 지웁니다: {out}")
        shutil.rmtree(out, onexc=_force_remove)

    # 줄바꿈 변환 없이 복원해 diff 문맥이 그대로 맞게 한다
    _git(["-c", "core.autocrlf=false", "clone", "-q", "--branch", "main", str(BUNDLE), str(out)])
    head = _git(["rev-parse", "HEAD"], out)
    # 원격 주소는 비공개 레포로 되돌려, 화면이 읽는 repo_url 이 실제 제품 레포가 되게 한다
    _git(["remote", "set-url", "origin", meta["repo_url"]], out)
    _git(["config", "core.autocrlf", "false"], out)
    _git(["config", "user.email", DEMO_MAIL], out)
    _git(["config", "user.name", DEMO_NAME], out)

    if sc.get("head_sha") and sc["head_sha"] != head:
        print(f"주의: 시나리오 head_sha({sc['head_sha'][:12]})가 번들 HEAD({head[:12]})와 다릅니다.")

    diff_text = (SCN_DIR / sc["diff_file"]).read_text(encoding="utf-8")
    files, parse_warnings = parse_diff(diff_text)
    applied = apply_diff(out, files)
    problems = parse_warnings + applied.warnings
    for w in problems:
        print("경고:", w)

    print(f"\n시연용 폴더: {out}")
    print(f"시나리오: {sc['id']} — {sc['title']}")
    print(f"HEAD: {head}  (커밋 없이 작업 트리만 변경)")
    print("변경 파일:")
    print(_git(["status", "--short"], out) or "  (변경 없음)")
    return 1 if problems else 0


def main() -> int:
    """명령줄 진입점."""
    ap = argparse.ArgumentParser(description="번들에서 시연용 폴더를 만든다.")
    ap.add_argument("scenario", nargs="?", help="시나리오 id (예: S01)")
    ap.add_argument("--list", action="store_true", help="시나리오 목록 보기")
    ap.add_argument("--out", default=str(DEMO_DIR / "work"), help="만들 폴더(기본 demo/work)")
    ap.add_argument("--force", action="store_true", help="이미 있으면 지우고 다시 만들기")
    args = ap.parse_args()
    if args.list or not args.scenario:
        print_list(load_scenarios())
        return 0
    return make_demo(args.scenario, Path(args.out), args.force)


if __name__ == "__main__":
    sys.exit(main())
