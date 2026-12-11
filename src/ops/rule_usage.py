"""규칙 사용 현황(관리자용): 리뷰 에이전트가 실제로 인용한 지식 규칙 ID(`CR-SQL-001`, `FD-APV-002` 등)를 센다.

- 출처: 리뷰 보관 파일(`REVIEW_ARCHIVE_DIR/*.md`, SERVICE.md 정책 10)과, 있으면 평가 결과 JSON(`evaluation/results/*.json`).
- 에이전트가 쓴 답변 글만 센다. 보관 파일의 머리 정보(IP·메일·이름)·요청 diff·trace·후속 질문의 사용자 질문은 읽지 않는다.
- 리뷰 answer 와 후속 질문 답변을 따로 세고, 리뷰 answer 는 등급 절(치명적/개선사항/사소한 사항, 그 밖은 기타)별로 나눈다.
- 지식 문서(`load_chunks`, 임베딩·Chroma 없이)와 맞춰 규칙 제목·문서를 붙이고, 한 번도 인용되지 않은 규칙과
  지식에 없는 ID(지어낸 인용이거나 나중에 바뀐 번호)를 보여 준다.
- 보관 파일·평가 결과는 읽기만 한다. 결과에는 식별 정보 없이 파일 이름·요청 id·문항 id 만 담는다.
- 웹 경로는 없다. 실행기는 `scripts/rule_usage.py`. 이 모듈은 출력(print)을 하지 않는다.
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from src.core.settings import FRONTEND_DIR, Settings, get_settings

# 규칙 ID. `\b` 는 한글 조사가 바로 붙으면(`CR-PY-005와`) 경계로 보지 않으므로 영숫자 경계만 본다.
_RULE_ID = re.compile(r"(?<![A-Za-z0-9_-])(?:CR|FD)-[A-Z]{2,3}-\d{3}(?![0-9])")
SEVERITIES = ("치명적", "개선사항", "사소한 사항")
OTHER = "기타"
_ARCHIVE_NAME = re.compile(r"^(\d{8})-\d{6}(?:-\d+)?_(.+)\.md$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_SEVERITY = re.compile(r"^(치명적|개선사항|사소한 사항)(?:\s|\(|$)")
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")


@dataclass
class Answer:
    """에이전트 답변 한 건. kind 는 review(리뷰 answer) 또는 followup(후속 질문 답변)."""

    review: str  # 같은 리뷰를 묶는 키(보관 파일 이름, 평가 결과는 `파일:문항#회차`)
    kind: str
    text: str
    origin: str  # archive | eval


@dataclass
class Sources:
    """읽은 답변과 읽은 파일 목록."""

    answers: list[Answer] = field(default_factory=list)
    archive_files: list[str] = field(default_factory=list)
    eval_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)  # 형식이 맞지 않아 건너뛴 평가 결과 파일
    followups_skipped: int = 0  # 턴에 세지 않은 후속 질문(차단·범위 밖 고정 안내)


# ── 마크다운 나누기 ───────────────────────────────────────────────


def _lines_outside_fence(text: str) -> Iterable[tuple[str, bool]]:
    """(줄, 코드 울타리 안인지)를 차례로 돌려준다. 울타리 안의 `#` 줄은 제목이 아니다."""
    fence = ""
    for line in text.splitlines():
        m = _FENCE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line.strip()[len(m.group(1)):].strip():
                fence = ""
            yield line, True
            continue
        if m:
            fence = m.group(1)
            yield line, True
            continue
        yield line, False


def split_archive(text: str) -> tuple[str, list[tuple[str, bool]]]:
    """보관 `.md` 에서 리뷰 answer 와 후속 질문 답변을 꺼낸다.

    반환: (리뷰 answer, [(후속 답변, 턴에 센 질문인지)]). 보관 파일 구조(`access_log.archive_review`)를 따른다:
    `## 요청 diff` · `## 리뷰 결과` · `## trace` · `## 후속 질문 N`(그 안의 `### 질문` / `### 답변`). 머리 정보·diff·trace·질문은 버린다.
    """
    sections: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    for line, fenced in _lines_outside_fence(text):
        if not fenced and line.startswith("## "):
            current = []
            sections.append((line[3:].strip(), current))
            continue
        if current is not None:
            current.append(line)
    review = ""
    followups: list[tuple[str, bool]] = []
    for title, body in sections:
        if title == "리뷰 결과":
            review = "\n".join(body)
        elif title.startswith("후속 질문"):
            followups.append((_followup_answer(body), title != "후속 질문(턴에 세지 않음)"))
    return review, followups


def _followup_answer(body: list[str]) -> str:
    """후속 질문 절에서 `### 답변` 아래만 남긴다(사용자 질문은 버린다)."""
    out: list[str] = []
    taking = False
    for line, fenced in _lines_outside_fence("\n".join(body)):
        if not fenced and line.startswith("### ") and not line.startswith("#### "):
            taking = line[4:].strip() == "답변"
            continue
        if taking:
            out.append(line)
    return "\n".join(out)


def cited_ids(answer: str) -> list[tuple[str, str]]:
    """답변에서 인용한 규칙 ID 를 (ID, 등급 절) 목록으로 뽑는다. 제목 단계와 무관하게(`###`·`####`) 등급 제목을 알아본다.

    등급 제목 아래는 같은 단계 이상의 다음 제목이 나올 때까지 그 등급이다. 등급 밖(요약·결론·참고)은 기타.
    """
    out: list[tuple[str, str]] = []
    sev, sev_level = OTHER, 0
    for line, fenced in _lines_outside_fence(answer or ""):
        if not fenced:
            m = _HEADING.match(line)
            if m:
                level, title = len(m.group(1)), m.group(2)
                s = _SEVERITY.match(title)
                if s:
                    sev, sev_level = s.group(1), level
                elif sev_level and level <= sev_level:
                    sev, sev_level = OTHER, 0
        out += [(rid, sev) for rid in _RULE_ID.findall(line)]
    return out


# ── 출처 읽기 ─────────────────────────────────────────────────────


def read_archive(archive_dir: Path, start: date | None = None, end: date | None = None, sources: Sources | None = None) -> Sources:
    """보관 폴더의 `.md` 를 읽는다(파일 이름의 날짜로 기간을 거른다, 양 끝 포함). 파일은 읽기만 한다."""
    out = sources or Sources()
    root = Path(archive_dir)
    if not root.is_dir():
        return out
    for p in sorted(root.glob("*.md")):
        m = _ARCHIVE_NAME.match(p.name)
        if not m:
            continue
        day = date(int(m.group(1)[:4]), int(m.group(1)[4:6]), int(m.group(1)[6:]))
        if (start and day < start) or (end and day > end):
            continue
        out.archive_files.append(p.name)
        review, followups = split_archive(p.read_text(encoding="utf-8", errors="replace"))
        out.answers.append(Answer(p.name, "review", review, "archive"))
        for text, counted in followups:
            if counted:
                out.answers.append(Answer(p.name, "followup", text, "archive"))
            else:
                out.followups_skipped += 1
    return out


def read_eval_results(path: Path, sources: Sources | None = None) -> Sources:
    """평가 결과 JSON(`run_eval.py` 출력: `{"runs": [[{"id", "answer", ...}]]}`)을 읽는다. 폴더면 그 안의 `*.json` 모두.

    형식이 다른 JSON(RAGAS 결과 등)은 건너뛰고 skipped_files 에 적는다. 평가 결과는 기간으로 거르지 않는다.
    """
    out = sources or Sources()
    p = Path(path)
    files = sorted(p.glob("*.json")) if p.is_dir() else [p]
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out.skipped_files.append(f.name)
            continue
        runs = data.get("runs") if isinstance(data, dict) else None
        items = [(n, it) for n, run in enumerate(runs or [], 1) if isinstance(run, list) for it in run
                 if isinstance(it, dict) and isinstance(it.get("answer"), str)]
        if not items:
            out.skipped_files.append(f.name)
            continue
        out.eval_files.append(f.name)
        for n, it in items:
            out.answers.append(Answer(f"{f.name}:{it.get('id', '?')}#{n}", "review", it["answer"], "eval"))
    return out


def load_rules(knowledge_dir: Path | str | None = None) -> dict[str, dict[str, str]]:
    """지식 폴더의 규칙 ID → {title, source, kind}. RAG 적재와 같은 로더를 쓴다(임베딩·Chroma 는 쓰지 않는다)."""
    from src.retriever import load_chunks

    rules: dict[str, dict[str, str]] = {}
    for chunk in load_chunks(knowledge_dir):
        md = chunk.metadata
        rid = md.get("rule_id")
        if rid and rid not in rules:  # 긴 규칙이 여러 조각으로 나뉘어도 한 번만
            rules[rid] = {"title": md.get("title", ""), "source": md.get("source", ""), "kind": md.get("kind", "")}
    return rules


# ── 집계 ─────────────────────────────────────────────────────────


def _blank() -> dict[str, Any]:
    return {"reviews": set(), "followups": 0, "mentions": 0, "review_mentions": 0, "followup_mentions": 0,
            "severity": Counter(), "where": []}


def aggregate(sources: Sources, rules: dict[str, dict[str, str]]) -> dict[str, Any]:
    """답변 목록과 규칙 목록을 합쳐 사용 현황 dict 를 만든다(JSON 으로 바로 내보낼 수 있는 값만)."""
    stats: dict[str, dict[str, Any]] = defaultdict(_blank)
    review_keys = {a.review for a in sources.answers if a.kind == "review"}
    for a in sources.answers:
        found = cited_ids(a.text)
        for rid, sev in found:
            st = stats[rid]
            st["mentions"] += 1
            if a.kind == "review":
                st["review_mentions"] += 1
                st["severity"][sev] += 1
            else:
                st["followup_mentions"] += 1
        for rid in {r for r, _ in found}:
            st = stats[rid]
            if a.kind == "review":
                st["reviews"].add(a.review)
            else:
                st["followups"] += 1
            label = a.review if a.kind == "review" else f"{a.review}(후속)"
            if label not in st["where"]:
                st["where"].append(label)

    def row(rid: str) -> dict[str, Any]:
        st = stats.get(rid) or _blank()
        info = rules.get(rid, {})
        return {"rule_id": rid, "title": info.get("title", ""), "source": info.get("source", ""), "kind": info.get("kind", ""),
                "known": rid in rules, "reviews": len(st["reviews"]), "followups": st["followups"], "mentions": st["mentions"],
                "review_mentions": st["review_mentions"], "followup_mentions": st["followup_mentions"],
                "severity": {k: st["severity"].get(k, 0) for k in (*SEVERITIES, OTHER)},
                "review_share": round(len(st["reviews"]) / len(review_keys), 3) if review_keys else 0.0,
                "where": list(st["where"])}

    known = [row(r) for r in sorted(rules)]
    unknown = [row(r) for r in sorted(set(stats) - set(rules))]
    rank = lambda r: (-(r["reviews"] + r["followups"]), -r["mentions"], r["rule_id"])  # noqa: E731
    cited = sorted((r for r in known if r["mentions"]), key=rank)
    never: dict[str, list[dict[str, str]]] = defaultdict(list)
    for r in known:
        if not r["mentions"]:
            never[r["source"]].append({"rule_id": r["rule_id"], "title": r["title"]})
    known_mentions = sum(r["mentions"] for r in known)
    docs: dict[str, dict[str, Any]] = {}
    for r in known:
        d = docs.setdefault(r["source"], {"source": r["source"], "kind": r["kind"], "rules": 0, "cited_rules": 0,
                                         "mentions": 0, "reviews": set()})
        d["rules"] += 1
        d["cited_rules"] += bool(r["mentions"])
        d["mentions"] += r["mentions"]
        d["reviews"].update(stats[r["rule_id"]]["reviews"] if r["rule_id"] in stats else ())
    per_doc = []
    for d in sorted(docs.values(), key=lambda x: (-x["mentions"], x["source"])):
        per_doc.append({**d, "reviews": len(d["reviews"]),
                        "share": round(d["mentions"] / known_mentions, 3) if known_mentions else 0.0})
    sev_total = Counter()
    for r in known + unknown:
        sev_total.update(r["severity"])
    totals = {
        "archive_files": len(sources.archive_files), "eval_files": len(sources.eval_files),
        "skipped_files": len(sources.skipped_files),
        "reviews": len(review_keys),
        "review_answers": sum(1 for a in sources.answers if a.kind == "review"),
        "followup_answers": sum(1 for a in sources.answers if a.kind == "followup"),
        "followups_skipped": sources.followups_skipped,
        "rules": len(rules), "cited_rules": len(cited), "never_cited_rules": len(rules) - len(cited),
        "unknown_ids": len(unknown), "mentions": known_mentions + sum(r["mentions"] for r in unknown),
        "unknown_mentions": sum(r["mentions"] for r in unknown),
        "severity": {k: sev_total.get(k, 0) for k in (*SEVERITIES, OTHER)},
    }
    return {"totals": totals, "cited": cited, "never_cited": dict(sorted(never.items())), "unknown": unknown,
            "per_doc": per_doc, "rules": known + unknown,
            "files": {"archive": sources.archive_files, "eval": sources.eval_files, "skipped": sources.skipped_files}}


def build_usage(archive_dir: Path | str | None = None, start: date | None = None, end: date | None = None,
                eval_paths: Iterable[Path | str] = (), knowledge_dir: Path | str | None = None,
                settings: Settings | None = None, use_archive: bool = True) -> dict[str, Any]:
    """설정의 보관 폴더·지식 폴더(또는 주어진 경로)로 사용 현황을 만든다."""
    s = settings or get_settings()
    if start and end and start > end:
        raise ValueError("시작 날짜가 끝 날짜보다 늦습니다")
    src = Sources()
    if use_archive:
        read_archive(Path(archive_dir) if archive_dir else Path(s.review_archive_dir), start, end, src)
    for p in eval_paths:
        if not Path(p).exists():
            raise ValueError(f"평가 결과 경로가 없습니다: {p}")
        read_eval_results(Path(p), src)
    report = aggregate(src, load_rules(knowledge_dir if knowledge_dir is not None else s.knowledge_dir))
    report["period"] = {"from": start.isoformat() if start else "", "to": end.isoformat() if end else ""}
    return report


# ── 내보내기 ─────────────────────────────────────────────────────


def _pct(v: float) -> str:
    return f"{v * 100:.0f}%"


def render_text(report: dict[str, Any], top: int = 10) -> str:
    """사람이 읽는 텍스트 보고서."""
    t = report["totals"]
    period = report.get("period", {})
    sev = t["severity"]
    lines = [
        "규칙 사용 현황",
        f"기간: {period.get('from') or '처음'} ~ {period.get('to') or '끝'} (보관 파일 기준, 평가 결과는 기간과 무관)",
        f"읽은 파일: 보관 .md {t['archive_files']}개 · 평가 결과 {t['eval_files']}개 · 건너뛴 파일 {t['skipped_files']}개",
        f"리뷰 {t['reviews']}건 · 후속 답변 {t['followup_answers']}건 (턴에 세지 않은 후속 {t['followups_skipped']}건 제외)",
        f"지식 규칙 {t['rules']}개 중 인용됨 {t['cited_rules']}개 · 한 번도 인용 안 됨 {t['never_cited_rules']}개 · 지식에 없는 ID {t['unknown_ids']}개",
        f"인용 총 {t['mentions']}회 (리뷰 등급별: 치명적 {sev['치명적']} · 개선사항 {sev['개선사항']} · 사소한 사항 {sev['사소한 사항']} · 기타 {sev[OTHER]})",
        "",
        f"[많이 인용된 규칙 상위 {top}] (리뷰 수 = 그 규칙을 인용한 리뷰 answer 수, 비율이 높으면 규칙이 너무 넓은지 확인)",
    ]
    if not report["cited"]:
        lines.append("  (인용된 규칙 없음)")
    for r in report["cited"][:top]:
        s = r["severity"]
        lines.append(f"  {r['rule_id']:<11} 리뷰 {r['reviews']}건({_pct(r['review_share'])}) · 후속 {r['followups']}건 · "
                     f"{r['mentions']}회 [치명 {s['치명적']}/개선 {s['개선사항']}/사소 {s['사소한 사항']}/기타 {s[OTHER]}] "
                     f"{r['title']} ({r['source']})")
    lines += ["", "[한 번도 인용되지 않은 규칙] (쓰이지 않거나 검색으로 닿지 않는 규칙일 수 있음)"]
    if not report["never_cited"]:
        lines.append("  (없음)")
    for source, items in report["never_cited"].items():
        lines.append(f"  {source} ({len(items)}개)")
        lines += [f"    {i['rule_id']} {i['title']}" for i in items]
    lines += ["", "[지식에 없는 ID] (지어낸 인용이거나 나중에 바뀐 번호)"]
    if not report["unknown"]:
        lines.append("  (없음)")
    for r in report["unknown"]:
        where = r["where"][:5] + ([f"외 {len(r['where']) - 5}곳"] if len(r["where"]) > 5 else [])
        lines.append(f"  {r['rule_id']} {r['mentions']}회 — {', '.join(where)}")
    lines += ["", "[문서별 인용 비중]"]
    for d in report["per_doc"]:
        lines.append(f"  {d['source']:<32} 규칙 {d['cited_rules']}/{d['rules']}개 인용 · {d['mentions']}회 ({_pct(d['share'])}) · 리뷰 {d['reviews']}건")
    return "\n".join(lines)


def check_csv_output(out: Path) -> Path:
    """CSV 저장 경로를 확인한다. 서버가 공개하는 frontend/ 안이거나 .csv 가 아니면 ValueError."""
    p = Path(out).expanduser().resolve()
    front = FRONTEND_DIR.resolve()
    if p == front or front in p.parents:
        raise ValueError(f"서버가 공개하는 폴더({front}) 안에는 파일을 만들 수 없습니다")
    if p.suffix.lower() != ".csv":
        raise ValueError("CSV 파일 이름은 .csv 로 끝나야 합니다")
    return p


CSV_HEADER = ("rule_id", "제목", "문서", "종류", "상태", "리뷰 수", "리뷰 비율", "후속 답변 수", "인용 횟수",
              "리뷰 answer 인용", "후속 답변 인용", *SEVERITIES, OTHER)


def write_csv(report: dict[str, Any], out: Path) -> Path:
    """규칙별 표를 CSV(UTF-8 BOM, Excel 용)로 쓴다. 지식에 없는 ID 도 상태 '지식에 없음' 으로 넣는다."""
    p = check_csv_output(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_HEADER)
        for r in report["rules"]:
            state = "지식에 없음" if not r["known"] else ("인용됨" if r["mentions"] else "미인용")
            w.writerow([r["rule_id"], r["title"], r["source"], r["kind"], state, r["reviews"], r["review_share"],
                        r["followups"], r["mentions"], r["review_mentions"], r["followup_mentions"],
                        *(r["severity"][k] for k in (*SEVERITIES, OTHER))])
    return p
