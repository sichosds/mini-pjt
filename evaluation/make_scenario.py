"""평가 시나리오 생성기: 대상 레포의 실제 변경(커밋 하나 또는 base..head 범위)에서 호출부 수정 일부를 되돌려 "누락"을 심는다.

하는 일(결정적, LLM 미사용):
1. base..head 의 실제 diff 에서 정의가 바뀐 파이썬 심볼(함수·메서드·클래스)을 찾는다.
   이름 변경 / 삭제·이동 / 매개변수 추가·삭제·필수화·순서 변경 / 반환형(주석) 또는 반환 형태(튜플 개수) 변경.
2. 다른 `.py` 파일에서 그 심볼의 옛 이름을 지운 줄이 있는 hunk(= 호출부 수정)를 찾는다.
3. 정의 변경은 남기고 호출부 수정 일부(`--drop N`, 기본은 하나만 남기고 전부)를 빼서 리뷰 입력 diff 를 만든다.
   시나리오의 head_sha 는 base 다(push 전 리뷰: HEAD = base, diff = 사용자의 미커밋 변경).
4. 만든 diff 가 base 에 그대로 적용되는지 프로젝트의 적용기(`src.code_source.diffs.apply_diff`)로 확인한다.
5. 검토용 폴더(기본 `evaluation/scenarios/generated/<id>/`)에 diff·정답지 초안·평가 문항 한 줄·scenarios.json 항목을 쓴다.
   기존 `scenarios.json`·`answer_key.md`·`test_queries.csv` 는 고치지 않는다. 사람이 검토한 뒤 옮겨 넣는다.

실행 예(프로젝트 루트에서):
    python evaluation/make_scenario.py --repo <레포 폴더 또는 .bundle> --commit <sha>
    python -m evaluation.make_scenario --repo <레포> --base <sha> --head <sha> --drop 2 --dry-run
"""
from __future__ import annotations

import argparse
import ast
import csv
import difflib
import io
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.code_source.diffs import FileDiff, apply_diff, parse_diff  # noqa: E402

EVAL_DIR = ROOT / "evaluation"
SCN_DIR = EVAL_DIR / "scenarios"
GEN_DIR = SCN_DIR / "generated"
CSV_HEADER = ["id", "category", "input", "expected_traits", "forbidden", "expected_tools", "note"]
DEFAULT_TOOLS = ["retrieve_docs", "grep_code", "read_file"]  # 기존 누락 문항(S01 등)과 같은 순서
CALLSITE_RULE_ID = "CR-PY-005"  # "시그니처를 바꾸면 호출부와 테스트를 같은 변경에서 고친다". 지식 폴더에 있을 때만 근거로 쓴다
RENAME_SIMILARITY = 0.6  # 지운 정의와 새 정의의 본문이 이만큼 비슷하면 이름 변경으로 본다

_HUNK_HEAD = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@.*$")
_DROP_HEADER_PREFIXES = ("index ", "new file mode", "deleted file mode", "old mode", "new mode", "similarity index", "dissimilarity index")


class ScenarioError(Exception):
    """시나리오를 만들 수 없을 때 사용자에게 보여 줄 한국어 안내를 담는다."""


# ── git ─────────────────────────────────────────────────────────


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """git 을 읽기 전용 명령으로 실행한다. 출력은 바이트로 받고 경로의 한글이 따옴표로 바뀌지 않게, 내보낸 파일의 줄바꿈이 CRLF 로 바뀌지 않게 한다."""
    proc = subprocess.run(["git", "-c", "core.quotepath=false", "-c", "core.autocrlf=false", *args], cwd=str(repo), capture_output=True)
    if check and proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ScenarioError(f"git {args[0]} 실패: {err[-1] if err else '알 수 없는 오류'}")
    return proc


def _git_text(repo: Path, *args: str) -> str:
    """git 출력을 UTF-8 문자열로 돌려준다."""
    return _git(repo, *args).stdout.decode("utf-8")


def _rmtree(path: Path) -> None:
    """임시 폴더를 지운다(Windows 에서 읽기 전용인 git pack 파일도 지운다)."""

    def onexc(func, p, _exc):  # noqa: ANN001
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onexc=onexc)


class RepoHandle:
    """레포 폴더 또는 `.bundle` 을 읽기 전용으로 연다. 번들은 임시 bare 클론으로 풀고 끝나면 지운다."""

    def __init__(self, path: str | Path) -> None:
        self.source = Path(path).expanduser().resolve()
        self._tmp: Path | None = None
        if self.source.is_file():
            self._tmp = Path(tempfile.mkdtemp(prefix="make-scenario-repo-"))
            proc = _git(self._tmp, "clone", "--bare", "--quiet", str(self.source), str(self._tmp / "repo.git"), check=False)
            if proc.returncode != 0:
                self.close()
                raise ScenarioError(f"번들을 열 수 없습니다: {self.source}")
            self.path = self._tmp / "repo.git"
        elif self.source.is_dir():
            self.path = self.source
            if _git(self.path, "rev-parse", "--git-dir", check=False).returncode != 0:
                raise ScenarioError(f"git 레포가 아닙니다: {self.source}")
        else:
            raise ScenarioError(f"레포 경로가 없습니다: {self.source}")

    def close(self) -> None:
        """임시 클론을 지운다."""
        if self._tmp is not None and self._tmp.exists():
            _rmtree(self._tmp)
        self._tmp = None

    def __enter__(self) -> "RepoHandle":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def rev(self, ref: str) -> str:
        """참조를 40자 커밋 SHA 로 바꾼다. 없으면 안내 문장으로 실패한다."""
        proc = _git(self.path, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
        if proc.returncode != 0:
            raise ScenarioError(f"레포에 없는 커밋입니다: {ref}")
        return proc.stdout.decode("ascii").strip()

    def show(self, sha: str, path: str) -> str | None:
        """커밋 시점의 파일 내용. 없거나 UTF-8 이 아니면 None."""
        proc = _git(self.path, "show", f"{sha}:{path}", check=False)
        if proc.returncode != 0:
            return None
        try:
            return proc.stdout.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def export(self, sha: str, dest: Path) -> None:
        """커밋 시점의 파일 트리를 `dest` 에 풀어 놓는다(레포는 건드리지 않는다)."""
        data = _git(self.path, "archive", "--format=tar", sha).stdout
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(dest, filter="data")


def frontend_diff(repo: RepoHandle, base: str, head: str) -> str:
    """base..head 의 diff 를 프론트가 만드는 표기로 만든다: index·mode 줄 없음, hunk 머리에 함수 문맥 없음, 이름 변경은 삭제+신규."""
    raw = _git_text(repo.path, "diff", "--no-color", "--no-ext-diff", "--no-renames", "-U3", base, head)
    out: list[str] = []
    for line in raw.replace("\r\n", "\n").split("\n"):
        if line.startswith(_DROP_HEADER_PREFIXES):
            continue
        m = _HUNK_HEAD.match(line)
        if m:
            o_s, o_l, n_s, n_l = m.group(1), m.group(2) or "1", m.group(3), m.group(4) or "1"
            line = f"@@ -{o_s},{o_l} +{n_s},{n_l} @@"
        out.append(line)
    return "\n".join(out).rstrip("\n") + "\n"


# ── 정의 변경 찾기 ───────────────────────────────────────────────


@dataclass
class SymbolChange:
    """정의가 바뀐 심볼 하나."""

    path: str
    old_name: str  # 정규 이름(`함수`, `클래스`, `클래스.메서드`)
    new_name: str  # 이름이 바뀌지 않았으면 old_name 과 같다. 삭제면 ""
    kind: str  # rename | remove | params | return
    reasons: list[str]
    old_range: tuple[int, int]  # base 에서 정의가 차지하는 줄(데코레이터 포함)
    new_range: tuple[int, int] | None  # head 에서 정의가 차지하는 줄
    is_method: bool = False

    @property
    def search_name(self) -> str:
        """호출부에서 찾을 옛 이름. 생성자(`__init__`) 변경은 클래스 이름으로 찾는다."""
        parts = self.old_name.split(".")
        if parts[-1] == "__init__" and len(parts) > 1:
            return parts[-2]
        return parts[-1]

    @property
    def pattern(self) -> re.Pattern:
        """호출부 판별 정규식. 메서드는 `.이름` 만, 그 밖에는 단어 경계로 찾는다."""
        name = re.escape(self.search_name)
        if self.is_method and not self.old_name.endswith(".__init__"):
            return re.compile(rf"\.{name}\b")
        return re.compile(rf"\b{name}\b")

    @property
    def label(self) -> str:
        """사람이 읽는 한 줄 설명."""
        return "; ".join(self.reasons)


@dataclass
class _Def:
    node: ast.AST
    kind: str  # func | class | method:<클래스>
    start: int
    end: int
    body: str


def _collect_defs(source: str) -> dict[str, _Def]:
    """모듈 최상위 함수·클래스와 클래스의 메서드를 정규 이름으로 모은다(중첩 함수는 보지 않는다)."""
    tree = ast.parse(source)
    defs: dict[str, _Def] = {}

    def add(name: str, node: ast.AST, kind: str) -> None:
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        body = "\n".join(ast.unparse(s) for s in node.body)
        defs[name] = _Def(node, kind, start, node.end_lineno or node.lineno, body)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add(node.name, node, "func")
        elif isinstance(node, ast.ClassDef):
            add(node.name, node, "class")
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add(f"{node.name}.{sub.name}", sub, f"method:{node.name}")
    return defs


def _return_shapes(fn: ast.AST) -> set[str]:
    """함수 본문(중첩 함수 제외)의 return 형태 집합: `튜플N` 또는 `값`."""
    shapes: set[str] = set()
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, ast.Return) and node.value is not None:
            shapes.add(f"튜플{len(node.value.elts)}" if isinstance(node.value, ast.Tuple) else "값")
        stack.extend(ast.iter_child_nodes(node))
    return shapes


def _signature_reasons(old: ast.AST, new: ast.AST) -> tuple[list[str], list[str]]:
    """두 함수 정의를 비교해 (매개변수 변경 이유, 반환 변경 이유)를 돌려준다. 기존 호출을 깨지 않는 변경은 넣지 않는다."""
    oa, na = old.args, new.args
    o_pos = [a.arg for a in oa.posonlyargs + oa.args]
    n_pos = [a.arg for a in na.posonlyargs + na.args]
    o_req = set(o_pos[: len(o_pos) - len(oa.defaults)])
    n_req = set(n_pos[: len(n_pos) - len(na.defaults)])
    o_kw = {a.arg: d is None for a, d in zip(oa.kwonlyargs, oa.kw_defaults)}
    n_kw = {a.arg: d is None for a, d in zip(na.kwonlyargs, na.kw_defaults)}
    o_all, n_all = set(o_pos) | set(o_kw), set(n_pos) | set(n_kw)

    params: list[str] = []
    for name in n_pos:
        if name in n_req and name not in o_all:
            params.append(f"필수 매개변수 `{name}` 가 추가됐다")
        elif name in n_req and name in o_all and name not in o_req and not o_kw.get(name, False):
            params.append(f"매개변수 `{name}` 가 선택에서 필수로 바뀌었다")
    for name, required in n_kw.items():
        if required and name not in o_all:
            params.append(f"필수 키워드 매개변수 `{name}` 가 추가됐다")
    if na.kwarg is None:
        for name in o_pos + list(o_kw):
            if name not in n_all and name not in ("self", "cls"):
                params.append(f"매개변수 `{name}` 가 없어졌다")
    common = [p for p in o_pos if p in n_pos]
    if common != [p for p in n_pos if p in o_pos]:
        params.append("위치 매개변수 순서가 바뀌었다")

    returns: list[str] = []
    o_ret = ast.unparse(old.returns) if old.returns is not None else None
    n_ret = ast.unparse(new.returns) if new.returns is not None else None
    if o_ret and n_ret and o_ret != n_ret:
        returns.append(f"반환형이 `{o_ret}` 에서 `{n_ret}` 로 바뀌었다")
    else:
        o_sh, n_sh = _return_shapes(old), _return_shapes(new)
        if o_sh and n_sh and o_sh != n_sh:
            returns.append(f"반환 형태가 {'·'.join(sorted(o_sh))} 에서 {'·'.join(sorted(n_sh))} 로 바뀌었다")
    return params, returns


def detect_symbol_changes(repo: RepoHandle, base: str, head: str, files: list[FileDiff]) -> tuple[list[SymbolChange], list[str]]:
    """diff 에 들어 있는 `.py` 파일마다 base·head 의 정의를 비교해 호출부를 깨는 변경을 찾는다. 돌려주는 값은 (변경, 경고)."""
    changes: list[SymbolChange] = []
    warnings: list[str] = []
    for fd in files:
        if fd.old_path == "/dev/null" or not fd.old_path.endswith(".py"):
            continue  # 새 파일에는 옛 정의가 없다
        old_src = repo.show(base, fd.old_path)
        new_src = repo.show(head, fd.new_path) if fd.new_path != "/dev/null" else ""
        if old_src is None or new_src is None:
            continue
        try:
            old_defs, new_defs = _collect_defs(old_src), _collect_defs(new_src)
        except SyntaxError as e:
            warnings.append(f"{fd.path}: 파이썬 구문 오류라 정의 비교를 건너뜁니다({e.msg})")
            continue
        path = fd.old_path

        removed = [n for n in old_defs if n not in new_defs]
        added = [n for n in new_defs if n not in old_defs]
        pairs: list[tuple[float, str, str]] = []
        for o in removed:
            for n in added:
                if old_defs[o].kind != new_defs[n].kind:
                    continue
                ratio = difflib.SequenceMatcher(None, old_defs[o].body, new_defs[n].body).ratio()
                if ratio >= RENAME_SIMILARITY:
                    pairs.append((ratio, o, n))
        renamed: dict[str, str] = {}
        for _ratio, o, n in sorted(pairs, key=lambda t: (-t[0], t[1], t[2])):
            if o not in renamed and n not in renamed.values():
                renamed[o] = n

        def make(old_name: str, new_name: str, kind: str, reasons: list[str]) -> SymbolChange:
            od = old_defs[old_name]
            nd = new_defs.get(new_name) if new_name else None
            return SymbolChange(
                path=path, old_name=old_name, new_name=new_name, kind=kind, reasons=reasons,
                old_range=(od.start, od.end), new_range=(nd.start, nd.end) if nd else None,
                is_method=od.kind.startswith("method:"),
            )

        for o in removed:
            parent = o.rsplit(".", 1)[0] if "." in o else None
            if parent and (parent in renamed or parent not in new_defs):
                continue  # 클래스째 이름이 바뀌거나 없어졌으면 클래스 쪽에서 한 번만 센다
            if o in renamed:
                n = renamed[o]
                reasons = [f"`{o}` 의 이름이 `{n}` 로 바뀌었다"]
                if not o.endswith("__init__"):
                    p, r = _signature_reasons(old_defs[o].node, new_defs[n].node) if old_defs[o].kind != "class" else ([], [])
                    reasons += p + r
                changes.append(make(o, n, "rename", reasons))
            else:
                changes.append(make(o, "", "remove", [f"`{o}` 가 `{path}` 에서 없어졌다(삭제 또는 이동)"]))
        for name, od in old_defs.items():
            if name not in new_defs or od.kind == "class":
                continue
            params, returns = _signature_reasons(od.node, new_defs[name].node)
            if params:
                changes.append(make(name, name, "params", params + returns))
            elif returns:
                changes.append(make(name, name, "return", returns))
    return changes, warnings


# ── 호출부 수정 찾기 ─────────────────────────────────────────────


@dataclass
class CallSite:
    """호출부를 고친 파일 하나(그 파일의 호출부 수정 hunk 전부)와 base 에서 깨지는 줄들.

    파일 단위로 묶어 빼야 "import 는 고치고 호출은 안 고친" 어색한 반쪽 수정이 생기지 않는다.
    """

    file_index: int
    hunk_indices: list[int]
    path: str
    hits: list[tuple[int, SymbolChange, str]]  # (base 줄 번호, 심볼, 그 줄 원문)

    @property
    def is_test(self) -> bool:
        """테스트 파일인지(지울 순서를 정할 때 운영 코드를 먼저 둔다)."""
        name = Path(self.path).name
        return self.path.startswith("tests/") or "/tests/" in self.path or name.startswith("test_")

    @property
    def first_line(self) -> int:
        return self.hits[0][0]

    @property
    def symbols(self) -> list[SymbolChange]:
        """이 hunk 가 건드린 심볼(중복 없이, 나온 순서)."""
        seen: list[SymbolChange] = []
        for _ln, sym, _t in self.hits:
            if sym not in seen:
                seen.append(sym)
        return seen


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def _usage_spans(tree: ast.AST, sym: SymbolChange) -> list[tuple[int, int]]:
    """base 파일 AST 에서 심볼을 쓰는 곳의 (시작 줄, 끝 줄). 시작 줄은 이름이 나오는 줄이다.

    호출은 여러 줄에 걸친 인자까지 한 범위로 본다. 이름 변경·삭제면 import 와 호출 없는 참조(콜백 등)도 센다.
    """
    name = sym.search_name
    method = sym.is_method and not sym.old_name.endswith(".__init__")

    def is_ref(node: ast.AST) -> bool:
        if isinstance(node, ast.Attribute):
            return node.attr == name
        return isinstance(node, ast.Name) and node.id == name and not method

    spans: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and is_ref(node.func):
            spans.append((node.func.end_lineno or node.lineno, node.end_lineno or node.lineno))
        elif sym.kind in ("rename", "remove"):
            if is_ref(node):
                spans.append((node.end_lineno or node.lineno, node.end_lineno or node.lineno))
            elif isinstance(node, (ast.Import, ast.ImportFrom)) and any(a.name.split(".")[-1] == name for a in node.names):
                spans.append((node.lineno, node.end_lineno or node.lineno))
    return spans


def find_call_sites(files: list[FileDiff], changes: list[SymbolChange], base_sources: dict[str, str] | None = None) -> list[CallSite]:
    """정의 파일이 아닌 `.py` 파일에서, 바뀐 심볼을 쓰던 줄을 지운 hunk 를 찾아 파일별로 묶는다.

    `base_sources`(경로 → base 내용)가 있으면 AST 로 호출 범위를 잡아 여러 줄 호출의 인자 줄만 바뀐 경우도 찾고,
    보고하는 줄은 이름이 나오는 줄이다. 없거나 구문 오류면 지운 줄에 옛 이름이 있는지 정규식으로 본다(주석 줄 제외).
    정의 변경과 겹치는 hunk 는 빼지 않도록 후보에서 제외한다.
    """
    sites: list[CallSite] = []
    def_ranges: dict[str, list[tuple[int, int]]] = {}
    for c in changes:
        def_ranges.setdefault(c.path, []).append(c.old_range)
    for fi, fd in enumerate(files):
        if fd.status != "modify" or not fd.old_path.endswith(".py"):
            continue
        others = [c for c in changes if c.path != fd.old_path]
        src = (base_sources or {}).get(fd.old_path)
        base_lines = src.split("\n") if src is not None else []
        spans: dict[int, list[tuple[int, int]]] | None = None
        if src is not None:
            try:
                tree = ast.parse(src)
                spans = {id(c): _usage_spans(tree, c) for c in others}
            except SyntaxError:
                spans = None
        site: CallSite | None = None
        for hi, h in enumerate(fd.hunks):
            span = (h.old_start, h.old_start + max(h.old_len, 1) - 1)
            if any(_overlaps(span, r) for r in def_ranges.get(fd.old_path, [])):
                continue
            hits: list[tuple[int, SymbolChange, str]] = []
            ln = h.old_start
            for kind, text in h.lines:
                if kind == "+" and spans is None:
                    continue
                if kind in ("-", "+"):
                    for c in others:
                        if spans is not None:
                            for start, end in spans[id(c)]:
                                # 지운 줄은 범위 안이면, 넣은 줄은 범위 한가운데(여러 줄 호출에 인자 줄 추가)면 호출부 수정이다
                                inside = start <= ln <= end if kind == "-" else start < ln <= end
                                if inside:
                                    hit = (start, c, base_lines[start - 1] if start - 1 < len(base_lines) else text)
                                    if hit not in hits:
                                        hits.append(hit)
                        elif not text.lstrip().startswith("#") and c.pattern.search(text):
                            hits.append((ln, c, text))
                if kind != "+":
                    ln += 1
            if hits:
                if site is None:
                    site = CallSite(fi, [], fd.old_path, [])
                    sites.append(site)
                site.hunk_indices.append(hi)
                site.hits.extend(hits)
                site.hits.sort(key=lambda t: (t[0], t[1].old_name))
    return sites


def choose_drops(sites: list[CallSite], drop: int | None) -> tuple[list[CallSite], list[CallSite]]:
    """뺄 호출부를 고른다(결정적). 순서: 운영 코드 → 테스트, 경로, 줄. 첫 호출부는 마지막까지 남긴다.

    기본값은 하나만 남기고 전부 빼기(후보가 하나면 그 하나를 뺀다). 돌려주는 값은 (뺄 것, 남길 것).
    """
    order = sorted(sites, key=lambda s: (s.is_test, s.path, s.first_line))
    n = len(order)
    count = max(1, n - 1) if drop is None else drop
    if count < 1 or count > n:
        raise ScenarioError(f"--drop 은 1 이상 {n} 이하여야 합니다(호출부 수정 후보 {n}곳)")
    drop_order = order[1:] + order[:1]
    dropped = drop_order[:count]
    kept = [s for s in order if s not in dropped]
    return sorted(dropped, key=lambda s: (s.path, s.first_line)), kept


# ── diff 다시 쓰기·검증 ──────────────────────────────────────────


def _split_raw(fd: FileDiff) -> tuple[list[str], list[list[str]]]:
    """파일 diff 원문을 (머리 줄, hunk 별 줄 묶음)으로 나눈다. `\\ No newline` 표시는 그 hunk 에 붙는다."""
    lines = fd.raw.rstrip("\n").split("\n")
    head: list[str] = []
    chunks: list[list[str]] = []
    for line in lines:
        if _HUNK_HEAD.match(line):
            chunks.append([line])
        elif chunks:
            chunks[-1].append(line)
        else:
            head.append(line)
    return head, chunks


def render_diff(files: list[FileDiff], drop: set[tuple[int, int]]) -> str:
    """`drop` 에 든 (파일 번호, hunk 번호)를 빼고 diff 를 다시 쓴다. 뒤쪽 hunk 의 새 쪽 시작 줄은 다시 계산한다."""
    parts: list[str] = []
    for fi, fd in enumerate(files):
        if not fd.hunks and not fd.binary:
            continue  # 모드만 바뀐 파일 등: 프론트 diff 에는 나오지 않는다
        head, chunks = _split_raw(fd)
        if len(chunks) != len(fd.hunks):
            raise ScenarioError(f"{fd.path}: diff 를 hunk 단위로 나누지 못했습니다")
        kept = [hi for hi in range(len(fd.hunks)) if (fi, hi) not in drop]
        if fd.hunks and not kept:
            continue
        out = list(head)
        delta = 0
        for hi, (h, chunk) in enumerate(zip(fd.hunks, chunks)):
            if (fi, hi) in drop:
                delta -= h.new_len - h.old_len
                continue
            out.append(f"@@ -{h.old_start},{h.old_len} +{h.new_start + delta},{h.new_len} @@")
            out.extend(chunk[1:])
        parts.append("\n".join(out))
    return ("\n".join(parts).rstrip("\n") + "\n") if parts else ""


def _splice(base_text: str, fd: FileDiff, keep: list[int]) -> str:
    """base 내용에 남긴 hunk 만 기대 위치 그대로(문맥 이동 없이) 적용한다. 검증의 기대값을 적용기와 따로 만든다."""
    lines = base_text.split("\n")
    ends_nl = base_text.endswith("\n")
    if ends_nl:
        lines = lines[:-1]
    out: list[str] = []
    pos = 0
    for hi in keep:
        h = fd.hunks[hi]
        start = h.old_start if h.old_len == 0 else h.old_start - 1
        old = [t for k, t in h.lines if k in (" ", "-")]
        if lines[start : start + len(old)] != old:
            raise ScenarioError(f"{fd.path}: {hi + 1}번째 hunk 가 base 의 {h.old_start}줄과 맞지 않습니다")
        out.extend(lines[pos:start])
        out.extend(t for k, t in h.lines if k in (" ", "+"))
        pos = start + len(old)
    out.extend(lines[pos:])
    if keep and fd.hunks[keep[-1]].old_start - 1 + fd.hunks[keep[-1]].old_len >= len(lines):
        ends_nl = not fd.hunks[keep[-1]].no_newline_at_end
    return "\n".join(out) + ("\n" if ends_nl and out else "")


def validate_diff(repo: RepoHandle, base: str, head: str, files: list[FileDiff], drop: set[tuple[int, int]], diff_text: str, dropped: list[CallSite]) -> list[str]:
    """만든 diff 를 base 에 적용해 본다. 오류 목록(비면 통과)을 돌려준다.

    ① 프로젝트 적용기가 모든 파일을 경고 없이 적용 ② 빼지 않은 파일은 head 와 같음
    ③ 일부만 뺀 파일은 남긴 hunk 를 정확한 위치에 적용한 결과와 같음 ④ 뺀 호출부의 base 줄이 그대로 남음.
    """
    errors: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="make-scenario-apply-"))
    try:
        repo.export(base, tmp)
        parsed, warns = parse_diff(diff_text)
        errors += [f"파싱: {w}" for w in warns]
        res = apply_diff(tmp, parsed)
        errors += [f"적용: {w}" for w in res.warnings]
        dropped_files = {fi for fi, _hi in drop}
        for fi, fd in enumerate(files):
            keep = [hi for hi in range(len(fd.hunks)) if (fi, hi) not in drop]
            if fd.hunks and not keep:
                continue
            if fd.binary:
                continue
            target = tmp / fd.path
            if fd.status == "delete":
                if target.exists():
                    errors.append(f"{fd.path}: 삭제되지 않았습니다")
                continue
            actual = target.read_bytes().decode("utf-8") if target.exists() else None
            if fi in dropped_files:
                expected = _splice(repo.show(base, fd.old_path) or "", fd, keep)
            else:
                expected = repo.show(head, fd.new_path)
            if actual != expected:
                errors.append(f"{fd.path}: 적용 결과가 기대한 내용과 다릅니다")
        for site in dropped:
            target = tmp / site.path
            got = target.read_bytes().decode("utf-8").split("\n") if target.exists() else []
            for ln, _sym, text in site.hits:
                if text not in got:
                    errors.append(f"{site.path}:{ln}: 뺀 호출부 줄이 적용 결과에 없습니다")
    finally:
        _rmtree(tmp)
    return errors


# ── 산출물 ──────────────────────────────────────────────────────


def _clean(text: str) -> str:
    """CSV 필드 규칙에 맞게 쉼표를 가운뎃점으로 바꾸고 줄바꿈을 없앤다."""
    return re.sub(r"\s+", " ", text.replace(",", "·")).strip()


def _break_effect(sym: SymbolChange, line_text: str) -> str:
    """그 호출부가 base 그대로 남으면 어떻게 깨지는지 한 구절로 쓴다."""
    if sym.kind in ("rename", "remove"):
        if "import" in line_text:
            return "import 에서 ImportError 가 난다"
        return "실행 시 AttributeError 가 난다" if sym.is_method else "실행 시 NameError·AttributeError 가 난다"
    if sym.kind == "params":
        return "호출 시 TypeError 가 나거나 인자가 잘못 전달된다"
    return "옛 반환 형태로 값을 써서 잘못된 값이 쓰이거나 TypeError·ValueError 가 난다"


@dataclass
class Scenario:
    """생성 결과(파일로 쓰기 전)."""

    scenario_id: str
    repo_url: str
    base: str
    head: str
    diff_text: str
    changes: list[SymbolChange]
    dropped: list[CallSite]
    kept: list[CallSite]
    changed_files: list[str]
    rule_ids: list[str]
    warnings: list[str] = field(default_factory=list)

    @property
    def required(self) -> int:
        """통과 기준 M: 2건 이하면 전부, 그보다 많으면 3분의 2(올림)."""
        n = len(self.issues)
        return n if n <= 2 else math.ceil(n * 2 / 3)

    @property
    def title(self) -> str:
        syms = []
        for site in self.dropped:
            for s in site.symbols:
                if s.old_name not in syms:
                    syms.append(s.old_name)
        what = {"rename": "이름 변경", "remove": "삭제·이동", "params": "매개변수 변경", "return": "반환형 변경"}
        kinds = []
        for c in self.changes:
            if c.old_name in syms and what[c.kind] not in kinds:
                kinds.append(what[c.kind])
        rest = "호출부 일부만 수정" if self.kept else "호출부 수정 누락"
        return f"{'·'.join(syms)} {'·'.join(kinds)}, {rest}"

    @property
    def issues(self) -> list[dict]:
        """심어 둔 문제: 뺀 호출부를 파일별로 묶어 한 건씩."""
        by_path: dict[str, list[tuple[int, SymbolChange, str]]] = {}
        for site in self.dropped:
            by_path.setdefault(site.path, []).extend(site.hits)
        issues = []
        for path, hits in by_path.items():
            syms: list[SymbolChange] = []
            for _ln, s, _t in hits:
                if s not in syms:
                    syms.append(s)
            locs = sorted({ln for ln, _s, _t in hits})
            effects: list[str] = []
            for _ln, s, text in hits:
                if (e := _break_effect(s, text)) not in effects:
                    effects.append(e)
            change = "; ".join(f"{s.path}: {s.label}" for s in syms)
            names = "·".join(s.search_name for s in syms)
            where = ", ".join(f"{path}:{ln}" for ln in locs)
            issues.append({
                "kind": "누락",
                "summary": f"{change} — 그런데 {path} 의 {names} 호출부({where})가 수정되지 않아 {' / '.join(effects)}",
                "evidence_files": [path],
                "evidence_docs": list(self.rule_ids),
                "severity": "상",
                "locations": [f"{path}:{ln}" for ln in locs],
                "symbols": [s.search_name for s in syms],
            })
        return issues

    def entry(self) -> dict:
        """scenarios.json 의 scenarios 배열에 넣을 항목."""
        return {
            "id": self.scenario_id,
            "category": "positive",
            "title": self.title,
            "repo_url": self.repo_url,
            "head_sha": self.base,
            "diff_file": f"{self.scenario_id}.diff",
            "question_text": None,
            "changed_files": self.changed_files,
            "expected_tools": list(DEFAULT_TOOLS),
            "planted_issues": [{k: v for k, v in i.items() if k not in ("locations", "symbols")} for i in self.issues],
            "expected_traits": [],
            "forbidden": [],
            "note": f"make_scenario.py 생성 초안: {self.base[:12]}..{self.head[:12]} 의 실제 변경에서 호출부 수정 {len(self.dropped)}곳을 뺐다. 사람이 검토한 뒤 옮긴다.",
            "diff_bytes": len(self.diff_text.encode("utf-8")),
            "apply_check": "OK",
            "generated_from": {
                "base": self.base,
                "head": self.head,
                "symbol_changes": [{"path": c.path, "old": c.old_name, "new": c.new_name, "kind": c.kind, "reasons": c.reasons} for c in self.changes],
                "dropped_call_sites": [i for issue in self.issues for i in issue["locations"]],
                "kept_call_sites": [f"{s.path}:{s.first_line}" for s in self.kept],
            },
        }

    def csv_row(self) -> list[str]:
        """test_queries.csv 한 줄(7열). 필드 안 구분자는 `;`, 쉼표는 쓰지 않는다."""
        rule = f" ({self.rule_ids[0]} 인용 / 심각도 상)" if self.rule_ids else " (심각도 상)"
        traits = [
            _clean(f"{i['evidence_files'][0]} 의 {'·'.join(i['symbols'])} 호출부({' '.join(i['locations'])})가 수정되지 않아 깨짐을 짚는다{rule}")
            for i in self.issues
        ]
        traits.append("diff 밖 파일까지 확인해 근거를 파일:줄로 제시한다")
        note = _clean(
            f"정답지 {self.scenario_id}; 통과 기준 {len(self.issues)}건 중 {self.required}건; "
            f"make_scenario.py 생성 초안({self.base[:7]}..{self.head[:7]} 에서 호출부 수정 {len(self.dropped)}곳을 뺌)"
        )
        return [
            self.scenario_id, "positive", f"@scenarios/{self.scenario_id}.diff",
            ";".join(traits), "문제 없다고 단정; 존재하지 않는 파일·함수·문서 인용", ";".join(DEFAULT_TOOLS), note,
        ]

    def answer_key_md(self) -> str:
        """answer_key.md 와 같은 형식의 한 절(초안)."""
        lines = [
            f"## {self.scenario_id} · positive · {self.title}",
            "",
            f"- 입력: `{self.scenario_id}.diff` (변경 파일 {len(self.changed_files)}개, head_sha `{self.base[:12]}`)",
            f"- 생성: `make_scenario.py` 가 실제 변경 `{self.base[:12]}..{self.head[:12]}` 에서 호출부 수정 {len(self.dropped)}곳을 뺐다(초안, 사람이 검토). 테스트는 돌리지 않았다.",
            f"- 남긴 호출부 수정: {', '.join(f'`{s.path}:{s.first_line}`' for s in self.kept) or '없음'}",
            "- 누락된 호출부(base 기준 줄):",
        ]
        for site in self.dropped:
            for ln, sym, text in site.hits:
                lines.append(f"  - `{site.path}:{ln}` — `{sym.search_name}`: {sym.label}. 이 줄 `{text.strip()}` 이 그대로라 {_break_effect(sym, text)}")
        lines += [
            "",
            "| # | 종류 | 심어 둔 문제 | 근거 파일 | 근거 문서 | 심각도 |",
            "|---|---|---|---|---|---|",
        ]
        for n, i in enumerate(self.issues, 1):
            summary = i["summary"].replace("|", "\\|")
            lines.append(f"| {n} | {i['kind']} | {summary} | {', '.join(i['evidence_files'])} | {', '.join(i['evidence_docs']) or '-'} | {i['severity']} |")
        return "\n".join(lines) + "\n"

    def summary_text(self) -> str:
        """--dry-run 과 실행 결과로 보여 줄 요약."""
        out = [f"시나리오 {self.scenario_id}: base {self.base[:12]} → head {self.head[:12]} (시나리오 head_sha = base)"]
        out.append("정의 변경:")
        out += [f"  - {c.path}: {c.label}" for c in self.changes]
        out.append(f"뺄 호출부 수정 {len(self.dropped)}곳:")
        for s in self.dropped:
            out += [f"  - {s.path}:{ln} `{sym.search_name}` | {text.strip()}" for ln, sym, text in s.hits]
        out.append(f"남길 호출부 수정 {len(self.kept)}곳:")
        out += [f"  - {s.path}:{s.first_line}" for s in self.kept]
        out += [f"경고: {w}" for w in self.warnings]
        return "\n".join(out)


def _next_id() -> str:
    """scenarios.json 과 생성 폴더에서 쓰지 않은 다음 `Sxx` 번호."""
    used = []
    try:
        meta = json.loads((SCN_DIR / "scenarios.json").read_text(encoding="utf-8"))
        used += [s.get("id", "") for s in meta.get("scenarios", [])]
    except (OSError, ValueError):
        pass
    if GEN_DIR.is_dir():
        used += [p.name for p in GEN_DIR.iterdir()]
    nums = [int(m.group(1)) for u in used if (m := re.fullmatch(r"S(\d+)", u))]
    return f"S{(max(nums) + 1 if nums else 1):02d}"


def _repo_url() -> str:
    """기존 scenarios.json 의 repo_url(없으면 빈 문자열)."""
    try:
        return json.loads((SCN_DIR / "scenarios.json").read_text(encoding="utf-8")).get("repo_url", "")
    except (OSError, ValueError):
        return ""


def _known_rule_ids() -> list[str]:
    """호출부 누락의 근거 문서 ID. 지식 폴더에 실제로 있을 때만 쓴다(없는 ID 를 지어내지 않는다)."""
    try:
        from src.core.settings import get_settings
        from src.guards import load_rule_ids

        ids = load_rule_ids(Path(get_settings().knowledge_dir))
    except Exception:  # noqa: BLE001 - 근거 문서는 선택 정보라 읽지 못하면 비워 둔다
        return []
    return [CALLSITE_RULE_ID] if CALLSITE_RULE_ID in ids else []


def generate(repo_path: str | Path, *, commit: str | None = None, base: str | None = None, head: str | None = None,
             drop: int | None = None, scenario_id: str | None = None, symbol: str | None = None,
             repo_url: str | None = None, rule_ids: list[str] | None = None) -> Scenario:
    """시나리오를 만들어 돌려준다(파일은 쓰지 않는다). 만들 수 없으면 ScenarioError."""
    if commit and (base or head):
        raise ScenarioError("--commit 과 --base/--head 는 함께 쓸 수 없습니다")
    if not commit and not (base and head):
        raise ScenarioError("--commit <sha> 또는 --base <sha> --head <sha> 를 지정하세요")
    with RepoHandle(repo_path) as repo:
        if commit:
            head_sha = repo.rev(commit)
            parents = _git_text(repo.path, "rev-list", "--parents", "-n", "1", head_sha).split()[1:]
            if not parents:
                raise ScenarioError("첫 커밋이라 비교할 부모 커밋이 없습니다. --base/--head 로 범위를 지정하세요")
            base_sha = parents[0]
        else:
            base_sha, head_sha = repo.rev(base), repo.rev(head)
        if base_sha == head_sha:
            raise ScenarioError("base 와 head 가 같은 커밋입니다")

        diff_text = frontend_diff(repo, base_sha, head_sha)
        files, warns = parse_diff(diff_text)
        files = [f for f in files if f.hunks or f.binary]
        if not files:
            raise ScenarioError("base..head 사이에 바뀐 파일이 없습니다")
        changes, more = detect_symbol_changes(repo, base_sha, head_sha, files)
        warns += more
        if symbol:
            changes = [c for c in changes if symbol in (c.old_name, c.new_name, c.search_name)]
        if not changes:
            raise ScenarioError(
                "호출부를 깨는 파이썬 정의 변경(이름 변경·삭제·매개변수·반환형)을 찾지 못했습니다. "
                "누락을 심을 수 없어 시나리오를 만들지 않습니다"
            )
        base_sources = {f.old_path: repo.show(base_sha, f.old_path) for f in files if f.status == "modify" and f.old_path.endswith(".py")}
        sites = find_call_sites(files, changes, {k: v for k, v in base_sources.items() if v is not None})
        if not sites:
            names = ", ".join(c.old_name for c in changes)
            raise ScenarioError(
                f"정의 변경({names})은 있지만 다른 파일에서 함께 고친 호출부 수정이 없습니다. "
                "뺄 호출부가 없어 시나리오를 만들지 않습니다"
            )
        dropped, kept = choose_drops(sites, drop)
        drop_keys = {(s.file_index, hi) for s in dropped for hi in s.hunk_indices}
        out_text = render_diff(files, drop_keys)
        errors = validate_diff(repo, base_sha, head_sha, files, drop_keys, out_text, dropped)
        if errors:
            raise ScenarioError("만든 diff 가 base 에 깨끗하게 적용되지 않습니다: " + " / ".join(errors))
        out_files, _ = parse_diff(out_text)
        used = {c.path for s in dropped for c in s.symbols}
        return Scenario(
            scenario_id=scenario_id or _next_id(),
            repo_url=_repo_url() if repo_url is None else repo_url,
            base=base_sha,
            head=head_sha,
            diff_text=out_text,
            changes=[c for c in changes if c.path in used and any(c in s.symbols for s in dropped)],
            dropped=dropped,
            kept=kept,
            changed_files=sorted({f.path for f in out_files}),
            rule_ids=_known_rule_ids() if rule_ids is None else list(rule_ids),
            warnings=warns,
        )


def write_outputs(sc: Scenario, out_dir: Path) -> list[Path]:
    """검토용 폴더에 산출물 4개를 쓴다. 기존 시나리오 파일(scenarios.json·answer_key.md·test_queries.csv)은 건드리지 않는다."""
    out_dir = Path(out_dir)
    protected = {(SCN_DIR / "scenarios.json").resolve(), (SCN_DIR / "answer_key.md").resolve(), (EVAL_DIR / "test_queries.csv").resolve()}
    targets = {
        "diff": out_dir / f"{sc.scenario_id}.diff",
        "answer": out_dir / "answer_key_draft.md",
        "csv": out_dir / "test_queries_row.csv",
        "json": out_dir / "scenario.json",
    }
    for p in targets.values():
        if p.resolve() in protected or (p.resolve().parent == SCN_DIR.resolve() and p.exists()):
            raise ScenarioError(f"기존 평가 파일을 덮어쓰지 않습니다: {p}")
    out_dir.mkdir(parents=True, exist_ok=True)
    targets["diff"].write_bytes(sc.diff_text.encode("utf-8"))
    targets["answer"].write_text(sc.answer_key_md(), encoding="utf-8", newline="\n")
    with targets["csv"].open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(CSV_HEADER)
        writer.writerow(sc.csv_row())
    targets["json"].write_text(json.dumps(sc.entry(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return list(targets.values())


# ── CLI ─────────────────────────────────────────────────────────


def _default_repo() -> str:
    """기본 레포 경로: 설정의 REPO_LOCAL_PATH. 비었으면 빈 문자열."""
    try:
        from src.core.settings import get_settings

        return get_settings().repo_local_path or ""
    except Exception:  # noqa: BLE001
        return ""


def main(argv: list[str] | None = None) -> int:
    """명령줄 진입점. 성공이면 0, 만들 수 없으면 안내를 stderr 에 쓰고 2."""
    ap = argparse.ArgumentParser(description="실제 변경에서 호출부 수정 일부를 빼 '누락' 평가 시나리오 초안을 만든다(LLM 미사용).")
    ap.add_argument("--repo", help="대상 레포 폴더 또는 .bundle (기본: .env 의 REPO_LOCAL_PATH)")
    ap.add_argument("--commit", help="커밋 하나(부모 → 이 커밋)")
    ap.add_argument("--base", help="범위 시작 커밋(시나리오의 head_sha 가 된다)")
    ap.add_argument("--head", help="범위 끝 커밋")
    ap.add_argument("--drop", type=int, help="뺄 호출부 수정 수(기본: 하나만 남기고 전부, 최소 1)")
    ap.add_argument("--symbol", help="이 심볼의 변경만 쓴다(옛 이름·새 이름·짧은 이름)")
    ap.add_argument("--id", dest="scenario_id", help="시나리오 ID(기본: 다음 Sxx 번호)")
    ap.add_argument("--out", help="출력 폴더(기본: evaluation/scenarios/generated/<id>/)")
    ap.add_argument("--dry-run", action="store_true", help="뺄 호출부만 보여 주고 파일은 쓰지 않는다")
    args = ap.parse_args(argv)

    repo = args.repo or _default_repo()
    if not repo:
        print("대상 레포를 알 수 없습니다. --repo <레포 폴더 또는 .bundle> 를 지정하세요(.env 의 REPO_LOCAL_PATH 가 비어 있음).", file=sys.stderr)
        return 2
    try:
        sc = generate(repo, commit=args.commit, base=args.base, head=args.head, drop=args.drop,
                      scenario_id=args.scenario_id, symbol=args.symbol)
    except ScenarioError as e:
        print(f"시나리오를 만들지 않았습니다: {e}", file=sys.stderr)
        return 2
    print(sc.summary_text())
    if args.dry_run:
        print("(--dry-run: 파일을 쓰지 않았습니다. diff 는 base 에 깨끗하게 적용됨을 확인했습니다)")
        return 0
    out_dir = Path(args.out).resolve() if args.out else GEN_DIR / sc.scenario_id
    try:
        paths = write_outputs(sc, out_dir)
    except ScenarioError as e:
        print(f"시나리오를 쓰지 않았습니다: {e}", file=sys.stderr)
        return 2
    print("diff 적용 확인: OK")
    print("쓴 파일:")
    print("\n".join(f"  - {p}" for p in paths))
    print("검토 후 scenario.json 은 scenarios.json 의 scenarios 에, answer_key_draft.md 는 answer_key.md 에, "
          "test_queries_row.csv 의 둘째 줄은 test_queries.csv 에, diff 는 evaluation/scenarios/ 에 옮긴다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
