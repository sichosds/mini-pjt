"""위키 키트를 위키 레포에 설치(복사)한다. 위키의 CLAUDE.md·AGENTS.md 는 건드리지 않는다.

복사하는 것:
  rules/wiki-kit.md          → <위키>/.claude/rules/wiki-kit.md   (Claude Code 가 자동으로 읽는 규약)
  tools/*.py                 → <위키>/.wiki-kit/
  tools/config.example.json  → <위키>/.wiki-kit/config.example.json, config.json 이 없으면 이것으로 만든다(있으면 절대 덮어쓰지 않음)

실행: python install.py <위키 레포 경로> [--force]
  이미 있는 파일이 다르면 건너뛰고 알린다. --force 면 규약·도구를 새 버전으로 덮어쓴다(config.json 은 제외).
표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def plan(wiki: Path) -> list:
    """(원본, 대상) 복사 목록."""
    items = [(HERE / "rules" / "wiki-kit.md", wiki / ".claude" / "rules" / "wiki-kit.md")]
    for p in sorted((HERE / "tools").glob("*.py")):
        items.append((p, wiki / ".wiki-kit" / p.name))
    items.append((HERE / "tools" / "config.example.json", wiki / ".wiki-kit" / "config.example.json"))
    return items


def install(wiki: Path, force: bool = False) -> dict:
    """복사하고 {"copied": [...], "same": [...], "skipped": [...], "config_created": bool} 를 돌려준다."""
    if not wiki.is_dir():
        raise ValueError(f"위키 폴더가 없습니다: {wiki}")
    if wiki.resolve() == HERE or HERE in wiki.resolve().parents:
        raise ValueError("키트 폴더 안에는 설치할 수 없습니다")
    res = {"copied": [], "same": [], "skipped": [], "config_created": False}
    for src, dst in plan(wiki):
        rel = dst.relative_to(wiki).as_posix()
        if dst.exists() and dst.read_bytes() == src.read_bytes():
            res["same"].append(rel)
            continue
        if dst.exists() and not force:
            res["skipped"].append(rel)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        res["copied"].append(rel)
    ignore = wiki / ".wiki-kit" / ".gitignore"
    # 에이전트 실행 기록·HTML 현황 리포트는 커밋하지 않는다(예전 설치에는 빠진 줄만 더한다)
    have = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    missing = [x for x in ("runs/", "reports/", "__pycache__/") if x not in have]
    if missing:
        prefix = "" if not have or ignore.read_text(encoding="utf-8").endswith("\n") else "\n"
        with ignore.open("a", encoding="utf-8") as f:
            f.write(prefix + "\n".join(missing) + "\n")
        res["copied"].append(".wiki-kit/.gitignore")
    cfg = wiki / ".wiki-kit" / "config.json"
    if not cfg.exists():
        shutil.copyfile(HERE / "tools" / "config.example.json", cfg)
        res["config_created"] = True
    return res


def main() -> int:
    """명령줄 진입점."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="위키 키트를 위키 레포에 설치")
    ap.add_argument("wiki", help="위키 레포 경로")
    ap.add_argument("--force", action="store_true", help="규약·도구를 새 버전으로 덮어쓴다(config.json 은 제외)")
    args = ap.parse_args()
    wiki = Path(args.wiki).expanduser().resolve()
    try:
        r = install(wiki, args.force)
    except ValueError as e:
        print(f"실패: {e}")
        return 1
    for rel in r["copied"]:
        print(f"  복사: {rel}")
    if r["same"]:
        print(f"  이미 같음: {len(r['same'])}개")
    for rel in r["skipped"]:
        print(f"  건너뜀(내용이 다름, 덮어쓰려면 --force): {rel}")
    if r["config_created"]:
        print("  만듦: .wiki-kit/config.json — source_repo·source_path·gh_host 를 채워 주세요")
    if not (wiki / ".git").exists():
        print("주의: 위키 폴더가 git 레포가 아닙니다. 점검기는 바뀐 파일을 git 으로 찾으므로 git 레포에서 쓰세요")
    print("\n다음: ① .wiki-kit/config.json 채우기 ② 위키 루트에서 python .wiki-kit/wiki_lint.py --all 로 현황 보기 ③ 변경을 커밋")
    return 0


if __name__ == "__main__":
    sys.exit(main())
