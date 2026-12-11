"""코드가 바뀌어 다시 확인해야 할 페이지를 찾는다. 모델을 부르지 않는다.

`status: verified` 페이지마다, frontmatter `sources` 에 해당하는 소스 파일이 `verified_commit` 이후 바뀌었는지 본다.
- 소스 로컬 체크아웃(config 의 source_path)이 있으면 git 으로, 없으면 `gh api compare` 로 비교한다.
- `--mark` 를 주면 바뀐 페이지의 frontmatter `status: verified` 줄만 `status: stale` 로 바꾼다(다른 줄은 건드리지 않는다).
  표시된 페이지는 "추측 검증" 절차로 다시 확인한다(규약 참고).

실행(위키 루트에서): python .wiki-kit/wiki_stale.py [--mark] [--json]
로컬 체크아웃을 쓰면 먼저 최신으로 받으세요: git -C <source_path> pull
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wikikit_common import (  # noqa: E402
    DEFAULT_ROOT, gh, git, list_pages, load_config, parse_frontmatter, read_text, source_dir, source_matches, utf8_console,
)


def changed_since(root: Path, cfg: Dict[str, Any], sha: str, cache: Dict[str, Optional[List[str]]]) -> Optional[List[str]]:
    """sha 이후 바뀐 소스 파일 목록. 비교할 수 없으면 None(커밋을 모르는 경우 등)."""
    if sha in cache:
        return cache[sha]
    src = source_dir(root, cfg)
    result: Optional[List[str]] = None
    if src:
        if _commit_exists(src, sha):
            out = git(["diff", "--name-only", sha, cfg.get("source_ref") or "HEAD", "--"], src)
            result = [x for x in out.splitlines() if x]
    elif cfg.get("source_repo"):
        try:
            out = gh(["api", f"repos/{cfg['source_repo']}/compare/{sha}...{cfg.get('source_branch') or 'main'}",
                      "--jq", ".files[].filename"], cfg)
            result = [x for x in out.splitlines() if x]
        except RuntimeError:
            result = None
    cache[sha] = result
    return result


def _commit_exists(src: Path, sha: str) -> bool:
    try:
        git(["cat-file", "-e", f"{sha}^{{commit}}"], src)
        return True
    except RuntimeError:
        return False


def find_stale(root: Path) -> Dict[str, Any]:
    """반환: {"stale": [{"page","verified_commit","files"}], "unknown": [{"page","reason"}], "already": [페이지], "checked": n}."""
    cfg = load_config(root)
    if not source_dir(root, cfg) and not cfg.get("source_repo"):
        raise RuntimeError(".wiki-kit/config.json 에 source_path(로컬 체크아웃) 또는 source_repo(owner/name)를 설정해 주세요")
    cache: Dict[str, Optional[List[str]]] = {}
    out: Dict[str, Any] = {"stale": [], "unknown": [], "already": [], "checked": 0}
    for rel in list_pages(root, cfg):
        try:
            fm, _, _ = parse_frontmatter(read_text(root / rel))
        except (UnicodeDecodeError, OSError):
            continue
        fm = fm or {}
        if fm.get("status") == "stale":
            out["already"].append(rel)
            continue
        if fm.get("status") != "verified":
            continue
        out["checked"] += 1
        sha = str(fm.get("verified_commit") or "")
        sources = fm.get("sources") or []
        sources = sources if isinstance(sources, list) else [sources]
        if not re.fullmatch(r"[0-9a-f]{7,40}", sha) or not sources:
            out["unknown"].append({"page": rel, "reason": "verified_commit 또는 sources 가 없음"})
            continue
        changed = changed_since(root, cfg, sha, cache)
        if changed is None:
            out["unknown"].append({"page": rel, "reason": f"커밋 {sha} 를 소스에서 찾지 못함(체크아웃을 최신으로 받았는지 확인)"})
            continue
        hit = [f for f in changed if source_matches(f, sources)]
        if hit:
            out["stale"].append({"page": rel, "verified_commit": sha, "files": hit})
    return out


def mark_stale(root: Path, pages: List[str]) -> int:
    """페이지의 frontmatter `status: verified` 줄만 `status: stale` 로 바꾼다. 바꾼 페이지 수."""
    n = 0
    for rel in pages:
        p = root / rel
        raw = p.read_bytes().decode("utf-8-sig")
        _, fm_lines, _ = parse_frontmatter(raw)
        lines = raw.splitlines(keepends=True)
        for i in range(min(fm_lines, len(lines))):
            if re.match(r"^status\s*:\s*verified\s*$", lines[i].rstrip("\r\n")):
                ending = lines[i][len(lines[i].rstrip("\r\n")):]
                lines[i] = "status: stale" + ending
                p.write_bytes("".join(lines).encode("utf-8"))
                n += 1
                break
    return n


def format_text(r: Dict[str, Any], marked: int) -> str:
    """사람(과 에이전트)이 읽을 결과."""
    lines = [f"verified 페이지 {r['checked']}개 확인: 코드가 바뀐 페이지 {len(r['stale'])}개"]
    for x in r["stale"]:
        lines.append(f"  {x['page']} (확인 {x['verified_commit'][:7]} 이후 바뀜: {', '.join(x['files'][:8])}{' …' if len(x['files']) > 8 else ''})")
    for x in r["unknown"]:
        lines.append(f"  판단 불가: {x['page']} — {x['reason']}")
    if r["already"]:
        lines.append(f"이미 stale 인 페이지 {len(r['already'])}개: {', '.join(r['already'][:20])}")
    if marked:
        lines.append(f"\n{marked}개 페이지를 status: stale 로 표시했습니다. log.md 끝에 이 줄을 추가하세요:")
        lines.append(f"## [{date.today().isoformat()}] stale | {marked}개 페이지 stale 표시")
    elif r["stale"]:
        lines.append("\n표시하려면 --mark 를 붙여 다시 실행하세요")
    return "\n".join(lines)


def main() -> int:
    """명령줄 진입점."""
    utf8_console()
    ap = argparse.ArgumentParser(description="코드가 바뀌어 다시 확인할 페이지 찾기")
    ap.add_argument("--mark", action="store_true", help="찾은 페이지를 status: stale 로 표시")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    args = ap.parse_args()
    root = Path(args.root).resolve()
    try:
        r = find_stale(root)
    except RuntimeError as e:
        print(f"실패: {e}")
        return 1
    marked = mark_stale(root, [x["page"] for x in r["stale"]]) if args.mark else 0
    print(json.dumps({**r, "marked": marked}, ensure_ascii=False, indent=1) if args.json else format_text(r, marked))
    return 0


if __name__ == "__main__":
    sys.exit(main())
