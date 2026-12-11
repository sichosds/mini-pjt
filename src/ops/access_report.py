"""접속 로그 리포트(관리자용, SERVICE.md 정책 10): `LOG_DIR/access-*.jsonl` 을 읽어 집계하고 HTML 파일 하나로 만든다.

- 웹으로 노출하지 않는다. 서버 PC 에서 관리자가 `scripts/access_report.py` 로 실행하고, 결과 파일만 로컬에 남는다.
  서버가 공개하는 `frontend/` 안에는 쓰지 않는다.
- 로그는 읽기만 한다(지우거나 고치지 않는다).
- 기본 리포트는 집계만 담는다(IP·메일·이름 없음). 사용자별 표는 `by_user=True` 일 때만, 그때도 가린 값으로 보인다
  (원문은 `raw_identity=True`). 메일·이름은 요청자가 보낸 자기 신고 값이라 인증된 신원이 아니다.
- 로그의 문자열(브랜치·레포 주소·이름 등)은 요청자가 보낸 값이므로 HTML 에 넣기 전에 모두 이스케이프한다.
- HTML 은 외부 자원(CDN·스크립트·폰트)을 불러오지 않는다. 차트는 SVG·CSS 로 그린다. 모양은 서비스 프론트와 맞춘다.
- 리뷰 목록의 '열기' 링크는 같은 PC 의 리뷰 보관 파일(`REVIEW_ARCHIVE_DIR/*.md`)을 렌더링한 보기 페이지(리포트 옆 `archive/*.html`)로 간다.
  보관 원본은 읽기만 하고, 보기 페이지는 리포트처럼 관리자 폴더에 남는 사본이다(리포트 본문에는 보관 내용을 넣지 않는다).
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

from src.core.settings import FRONTEND_DIR, Settings, get_settings
from src.ops.access_log import _SAFE_ID
from src.ops.md_view import render_markdown

_FILE = re.compile(r"^access-(\d{4}-\d{2}-\d{2})\.jsonl$")
GRADES = ("치명적", "개선사항", "사소한 사항")
# 응답 시간 목표(SERVICE.md §5): 5개 이하 2분, 30개 이하 3분, 그 위는 상한(60분)만
BUCKETS = (("1~5개", 1, 5, 120), ("6~30개", 6, 30, 180), ("31개 이상", 31, 10**9, None))
OUTCOME_LABELS = {"done": "보고서 완성", "notice": "안내 응답(범위 밖·빈 diff·HEAD 없음 등)", "timeout": "시간 상한 초과",
                  "disconnected": "연결 끊김", "error": "서버 오류"}
FOLLOWUP_LABELS = {"ok": "답변", "out_of_scope": "범위 밖", "injection": "공격·지침 빼내기 차단", "input": "입력 오류",
                   "missing": "없거나 만료된 리뷰", "locked": "잠긴 리뷰", "busy": "처리 중 중복", "limit": "턴 한도"}


@dataclass
class LogData:
    """읽은 로그. rows 는 기간 안의 줄, bad 는 읽지 못한 줄 수."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    bad: int = 0


def read_logs(log_dir: Path, start: date, end: date) -> LogData:
    """기간(양 끝 포함)의 접속 로그 파일을 읽는다. 깨진 줄은 세고 건너뛴다. 파일은 읽기만 한다."""
    out = LogData()
    if not log_dir.is_dir():
        return out
    for p in sorted(log_dir.iterdir()):
        m = _FILE.match(p.name)
        if not m or not (start.isoformat() <= m.group(1) <= end.isoformat()):
            continue
        out.files.append(p.name)
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    out.bad += 1
                    continue
                if not isinstance(row, dict) or not isinstance(row.get("ts"), str) or not isinstance(row.get("event"), str):
                    out.bad += 1
                    continue
                if start.isoformat() <= row["ts"][:10] <= end.isoformat():
                    out.rows.append(row)
    return out


# ── 가리기 ──

def mask_mail(mail: str) -> str:
    """`abcdef@corp.com` → `ab***f@corp.com`(서너 글자 이하면 `a***`)."""
    local, _, domain = (mail or "").partition("@")
    if not local:
        return ""
    shown = f"{local[:2]}***{local[-1]}" if len(local) > 4 else f"{local[:1]}***"
    return shown + (f"@{domain}" if domain else "")


def mask_ip(ip: str) -> str:
    """IPv4 는 마지막 자리, IPv6 는 앞 두 묶음 뒤를 가린다."""
    if not ip:
        return ""
    if ip.count(".") == 3:
        return ip.rsplit(".", 1)[0] + ".*"
    if ":" in ip:
        return ":".join(ip.split(":")[:2]) + ":*"
    return "*"


def mask_name(name: str) -> str:
    """첫 글자만 남긴다."""
    name = (name or "").strip()
    return name[:1] + "*" * min(len(name) - 1, 4) if name else ""


def _repo_label(url: str) -> str:
    """레포 주소에서 사용자 정보(`user:pass@`)를 떼고 `호스트/경로` 만 남긴다."""
    url = re.sub(r"^[a-z]+://", "", url or "", flags=re.I)
    url = re.sub(r"^[^@/]*@", "", url)
    return url.rstrip("/").removesuffix(".git")


# ── 집계 ──

def _pct(values: list[float], q: float) -> float:
    """가장 가까운 순위 방식의 백분위."""
    s = sorted(values)
    return s[max(0, math.ceil(q * len(s)) - 1)] if s else 0.0


def _dist(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    return {"n": len(values), "median": statistics.median(values), "p90": _pct(values, 0.9), "max": max(values)}


def aggregate(rows: Iterable[dict[str, Any]], start: date, end: date, by_user: bool = False, raw_identity: bool = False) -> dict[str, Any]:
    """로그 줄을 리포트 수치로 바꾼다. by_user 가 아니면 결과에 식별 정보가 들어가지 않는다."""
    days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    daily = {d: Counter() for d in days}
    hourly = Counter()
    events = Counter()
    outcomes, verdicts, repos, branches, models = Counter(), Counter(), Counter(), Counter(), Counter()
    fu_reasons, fu_status, rate_paths = Counter(), Counter(), Counter()
    elapsed_done: list[float] = []
    elapsed_fu: list[float] = []
    buckets: dict[str, list[float]] = defaultdict(list)
    findings_sum = Counter()
    done_with_findings = 0
    users: dict[str, dict[str, Any]] = {}
    reviews: list[dict[str, Any]] = []
    fu_by_rid = Counter()
    for r in rows:
        ev = r.get("event", "")
        events[ev] += 1
        d = r["ts"][:10]
        if d in daily:
            daily[d][ev] += 1
        if ev in ("query", "followup") and len(r["ts"]) >= 13 and r["ts"][11:13].isdigit():
            hourly[int(r["ts"][11:13])] += 1
        if ev == "query":
            out = str(r.get("outcome", "unknown"))
            outcomes[out] += 1
            if r.get("verdict"):
                verdicts[str(r["verdict"])] += 1
            repos[_repo_label(str(r.get("repo_url", ""))) or "(없음)"] += 1
            branches[str(r.get("branch") or "(없음)")] += 1
            if r.get("llm_model"):
                models[f"{r.get('llm_provider', '')} · {r['llm_model']}"] += 1
            el = r.get("elapsed_sec")
            if out == "done" and isinstance(el, (int, float)):
                elapsed_done.append(float(el))
                n = r.get("files") if isinstance(r.get("files"), int) else 0
                for label, lo, hi, _ in BUCKETS:
                    if lo <= n <= hi:
                        buckets[label].append(float(el))
            reviews.append({
                "ts": r["ts"][:16].replace("T", " "), "rid": str(r.get("request_id") or ""), "repo": _repo_label(str(r.get("repo_url", ""))),
                "branch": str(r.get("branch") or ""), "files": r.get("files") if isinstance(r.get("files"), int) else None,
                "outcome": out, "verdict": str(r.get("verdict") or ""), "elapsed": el if isinstance(el, (int, float)) else None,
                "findings": r["findings"] if isinstance(r.get("findings"), dict) else None,
            })
            if out == "done" and isinstance(r.get("findings"), dict):
                done_with_findings += 1
                for g in GRADES:
                    v = r["findings"].get(g, 0)
                    findings_sum[g] += v if isinstance(v, int) else 0
        elif ev == "followup":
            fu_reasons[str(r.get("reason", "unknown"))] += 1
            if r.get("request_id"):
                fu_by_rid[str(r["request_id"])] += 1
            fu_status[str(r.get("status", 200))] += 1
            if r.get("reason") == "ok" and isinstance(r.get("elapsed_sec"), (int, float)):
                elapsed_fu.append(float(r["elapsed_sec"]))
        elif ev == "rate_limited":
            rate_paths[str(r.get("path", ""))] += 1
        if by_user and ev in ("query", "followup"):
            mail, name, ip = str(r.get("git_mail") or ""), str(r.get("git_name") or ""), str(r.get("ip") or "")
            key = mail or f"ip:{ip}"
            u = users.setdefault(key, {"who": "", "name": "", "ip": set(), "query": 0, "followup": 0, "last": ""})
            u["who"] = (mail if raw_identity else mask_mail(mail)) or "(메일 없음)"
            u["name"] = (name if raw_identity else mask_name(name)) or u["name"]
            u["ip"].add(ip if raw_identity else mask_ip(ip))
            u[ev] += 1
            u["last"] = max(u["last"], r["ts"][:16])
    q = events["query"]
    result = {
        "start": start.isoformat(), "end": end.isoformat(), "events": dict(events),
        "daily": [(d, daily[d]["query"], daily[d]["followup"], daily[d]["visit"]) for d in days],
        "hourly": [hourly[h] for h in range(24)],
        "outcomes": outcomes.most_common(), "verdicts": verdicts.most_common(),
        "done_rate": (outcomes["done"] / q) if q else None,
        "change_rate": (verdicts["변경 요청"] / sum(verdicts.values())) if verdicts else None,
        "findings_avg": {g: findings_sum[g] / done_with_findings for g in GRADES} if done_with_findings else {},
        "elapsed": _dist(elapsed_done), "elapsed_followup": _dist(elapsed_fu),
        "buckets": [(label, target, _dist(buckets[label])) for label, _, _, target in BUCKETS],
        "repos": repos.most_common(20), "branches": branches.most_common(15), "models": models.most_common(),
        "followup_reasons": fu_reasons.most_common(), "followup_status": fu_status.most_common(),
        "blocked": fu_reasons["injection"], "locked": fu_reasons["locked"], "rate_limited": rate_paths.most_common(),
        "users": None,
        "reviews": sorted(({**rv, "followups": fu_by_rid[rv["rid"]]} for rv in reviews), key=lambda rv: rv["ts"], reverse=True),
    }
    if by_user:
        result["users"] = sorted(
            ({**u, "ip": ", ".join(sorted(x for x in u["ip"] if x))} for u in users.values()),
            key=lambda u: (-(u["query"] + u["followup"]), u["who"]))
    return result


# ── HTML ──
# 화면 모양은 서비스 프론트(frontend/app.css)와 맞춘다: 회색 바탕, 흰 카드(반경 20), 앱 바와 브랜드 마크, 목록 머리글, 배지.
# 리포트는 다른 폴더에 혼자 열리는 파일이라 app.css 를 불러오지 않고 필요한 값만 옮겨 둔다.

_CSS = """
:root{--grey50:#f9fafb;--grey100:#f2f4f6;--grey200:#e5e8eb;--grey300:#d1d6db;--grey500:#8b95a1;--grey600:#6b7684;--grey700:#4e5968;--grey800:#333d4b;--grey900:#191f28;
--blue300:#64a8ff;--blue500:#3182f6;--blue-solid:#1b64da;--blue-ink:#1757b8;--red-ink:#b71c2a;--green-ink:#016d43;--yellow-ink:#8f4d00;
--tint-blue:rgba(49,130,246,.16);--tint-red:rgba(244,67,54,.16);--tint-green:rgba(2,162,98,.16);--tint-yellow:rgba(255,179,49,.16);--tint-grey:rgba(0,23,51,.06);
--paper:#fff;--gutter:24px;
--font:"SF Pro KR","SF Pro Display",-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR",system-ui,sans-serif;
--mono:ui-monospace,"D2Coding",Consolas,monospace}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--grey100);color:var(--grey900);font-family:var(--font);font-size:15px;line-height:1.5;word-break:keep-all;overflow-wrap:break-word}
h1,h2,p{margin:0}:focus-visible{outline:2px solid var(--blue500);outline-offset:2px}
.app-bar{position:sticky;top:0;z-index:2;background:var(--paper);border-bottom:1px solid var(--grey200)}
.app-bar__in{display:flex;align-items:center;justify-content:space-between;gap:24px;max-width:1240px;margin:0 auto;padding:14px 32px}
.brand{display:flex;align-items:center;gap:10px;font-size:17px;line-height:25.5px;font-weight:700;color:var(--grey900);white-space:nowrap}
.brand__mark{display:inline-grid;place-items:center;width:32px;height:32px;border-radius:10px;background:var(--blue-solid);color:#fff}.brand__mark svg{width:18px;height:18px}
.container{max-width:1240px;margin:0 auto;padding:0 32px 64px}
.top{padding:16px 0 12px}.top__title{font-size:24px;line-height:32px;font-weight:700;color:var(--grey800)}.top__sub{margin-top:2px;font-size:14px;line-height:21px;color:var(--grey700)}
.card{background:var(--paper);border-radius:20px;padding:0 0 16px;margin:0 0 20px;overflow:hidden}
.list-header{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:24px var(--gutter) 8px}
.list-header__title{font-size:17px;line-height:25.5px;font-weight:700;color:var(--grey800)}
.list-header__right{font-size:13px;line-height:19.5px;color:var(--grey700)}
.list-header__desc{padding:0 var(--gutter) 8px;font-size:13px;line-height:19.5px;color:var(--grey600)}
.body{padding:0 var(--gutter)}
.notice{display:flex;gap:12px;align-items:flex-start;padding:16px var(--gutter);font-size:14px;line-height:21px;color:var(--grey700)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:0 0 20px}
.stat{background:var(--paper);border-radius:20px;padding:18px var(--gutter)}
.stat b{display:block;font-size:26px;line-height:34px;font-weight:700;color:var(--grey800);font-variant-numeric:tabular-nums}
.stat span{font-size:13px;line-height:19.5px;color:var(--grey600)}
.grid2{display:grid;grid-template-columns:minmax(0,1fr);gap:0 20px}@media(min-width:960px){.grid2{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:14px;line-height:21px}
th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--grey100);vertical-align:middle}th:first-child,td:first-child{padding-left:0}th:last-child,td:last-child{padding-right:0}
th{color:var(--grey600);font-weight:600;font-size:13px;white-space:nowrap}td{color:var(--grey800)}td.n,th.n{text-align:right;white-space:nowrap}
tr:last-child td{border-bottom:0}.muted{color:var(--grey600)}.mono{font-family:var(--mono);font-size:13px}
.bar{height:8px;background:var(--blue500);border-radius:40px;min-width:3px}.bar-track{background:var(--grey100);border-radius:40px}
.bad{color:var(--red-ink);font-weight:700}
.badge{display:inline-flex;align-items:center;padding:3px 7px;font-size:12px;line-height:18px;font-weight:700;border-radius:11px;white-space:nowrap}
.badge--blue{background:var(--tint-blue);color:var(--blue-ink)}.badge--red{background:var(--tint-red);color:var(--red-ink)}
.badge--green{background:var(--tint-green);color:var(--green-ink)}.badge--yellow{background:var(--tint-yellow);color:var(--yellow-ink)}.badge--grey{background:var(--tint-grey);color:var(--grey700)}
.legend{display:flex;gap:14px;font-size:13px;color:var(--grey600)}.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}
.link{font-size:13px;font-weight:600;color:var(--blue-ink);text-decoration:none;white-space:nowrap}.link:hover{text-decoration:underline}
.scroll{overflow-x:auto}.scroll--list{max-height:560px;overflow:auto}.scroll--list th{position:sticky;top:0;background:var(--paper);z-index:1}
svg text{font-family:var(--font);font-size:12px;fill:var(--grey600)}
footer{padding:4px 4px 0;font-size:13px;line-height:19.5px;color:var(--grey600)}
@media(max-width:640px){.app-bar__in{padding:12px 16px}.container{padding:0 16px 48px}:root{--gutter:20px}}
"""

_MARK = ('<span class="brand__mark" aria-hidden="true"><svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="2" '
         'stroke-linecap="round"><path d="M3.5 5.5h6M6.5 2.5v6"/><path d="M8.5 13.5h6"/></svg></span>')
_OUTCOME_BADGE = {"done": ("완성", "green"), "notice": ("안내", "grey"), "timeout": ("시간 초과", "red"), "disconnected": ("연결 끊김", "yellow"),
                  "error": ("오류", "red")}
_VERDICT_BADGE = {"승인": "green", "변경 요청": "red"}


def _e(v: Any) -> str:
    return escape(str(v), quote=True)


def _sec(v: float) -> str:
    return f"{v:.0f}초" if v < 120 else f"{v / 60:.1f}분"


def _badge(text: str, color: str) -> str:
    return f'<span class="badge badge--{color}">{_e(text)}</span>'


def _bars_svg(items: list[tuple[str, list[int]]], colors: tuple[str, ...], every: int = 1, height: int = 150) -> str:
    """세로 누적 막대. items = [(x 라벨, [값1, 값2..])]. 가로 1000 단위로 그려 화면 폭에 비율대로 맞춘다(글자가 늘어나지 않게)."""
    n = max(len(items), 1)
    w, top, left = 1000, 16, 34
    peak = max([sum(v) for _, v in items] + [1])
    bw = (w - left) / n
    parts = [f'<svg viewBox="0 0 {w} {height + top + 26}" width="100%" role="img">']
    for frac in (0.5, 1.0):
        y = top + height - frac * height
        parts.append(f'<line x1="{left}" x2="{w}" y1="{y:.1f}" y2="{y:.1f}" stroke="#e5e8eb"/><text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{_e(round(peak * frac))}</text>')
    for i, (label, vals) in enumerate(items):
        x0 = left + i * bw
        y = top + height
        for j, (v, c) in enumerate(zip(vals, colors)):
            h = v / peak * height
            if h:
                rx = 4 if j == len([x for x in vals if x]) - 1 else 0
                parts.append(f'<rect x="{x0 + bw * 0.2:.1f}" y="{y - h:.1f}" width="{bw * 0.6:.1f}" height="{h:.1f}" rx="{rx}" fill="{c}"><title>{_e(label)}: {_e(v)}</title></rect>')
            y -= h
        if i % every == 0:
            parts.append(f'<text x="{x0 + bw / 2:.1f}" y="{top + height + 18}" text-anchor="middle">{_e(label)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _table(rows: list[tuple[str, int]], head: tuple[str, str] = ("항목", "건수")) -> str:
    if not rows:
        return '<p class="muted">기록 없음</p>'
    total = sum(v for _, v in rows) or 1
    peak = max(v for _, v in rows) or 1
    body = "".join(f'<tr><td>{_e(k)}</td><td class="n">{_e(v)}</td><td class="n muted">{v / total:.0%}</td>'
                   f'<td style="width:32%"><div class="bar-track"><div class="bar" style="width:{v / peak * 100:.0f}%"></div></div></td></tr>' for k, v in rows)
    return f'<table><tr><th>{_e(head[0])}</th><th class="n">{_e(head[1])}</th><th class="n">비율</th><th></th></tr>{body}</table>'


def _section(title: str, body: str, desc: str = "", right: str = "") -> str:
    d = f'<p class="list-header__desc">{desc}</p>' if desc else ""
    r = f'<div class="list-header__right">{right}</div>' if right else ""
    return f'<section class="card"><div class="list-header"><h2 class="list-header__title">{_e(title)}</h2>{r}</div>{d}<div class="body">{body}</div></section>'


def _reviews_table(reviews: list[dict[str, Any]], links: dict[str, str], limit: int) -> str:
    if not reviews:
        return '<p class="muted">기록 없음</p>'
    rows = []
    for rv in reviews[:limit]:
        label, color = _OUTCOME_BADGE.get(rv["outcome"], (rv["outcome"], "grey"))
        verdict = _badge(rv["verdict"], _VERDICT_BADGE.get(rv["verdict"], "grey")) if rv["verdict"] else '<span class="muted">-</span>'
        f = rv["findings"] or {}
        found = " · ".join(f"{g[:2]} {f.get(g, 0)}" for g in GRADES) if f else "-"
        href = links.get(rv["rid"])
        link = f'<a class="link" href="{_e(href)}" target="_blank" rel="noopener">열기</a>' if href else '<span class="muted">-</span>'
        rows.append(
            f'<tr><td class="muted" style="white-space:nowrap">{_e(rv["ts"])}</td>'
            f'<td>{_e(rv["repo"] or "(없음)")}<br><span class="mono muted">{_e(rv["branch"] or "-")}</span></td>'
            f'<td class="n">{_e(rv["files"] if rv["files"] is not None else "-")}</td><td>{_badge(label, color)}</td><td>{verdict}</td>'
            f'<td class="muted" style="white-space:nowrap">{_e(found)}</td>'
            f'<td class="n">{_sec(rv["elapsed"]) if rv["elapsed"] is not None else "-"}</td><td class="n">{rv["followups"]}</td><td>{link}</td></tr>')
    more = f'<p class="muted" style="margin-top:8px">최근 {limit}건만 보입니다(전체 {len(reviews)}건). 기간을 줄이거나 --reviews 로 늘리세요.</p>' if len(reviews) > limit else ""
    return ('<div class="scroll scroll--list"><table><tr><th>시각</th><th>레포 · 브랜치</th><th class="n">파일</th><th>결과</th><th>결론</th><th>지적</th>'
            '<th class="n">소요</th><th class="n">후속</th><th>보관</th></tr>' + "".join(rows) + "</table></div>" + more)


def render_html(st: dict[str, Any], files: list[str], bad: int, generated: str, links: dict[str, str] | None = None,
                archive_state: str = "", max_reviews: int = 300) -> str:
    """집계 결과를 외부 자원 없는 HTML 한 장으로 만든다. 모든 값은 이스케이프한다.

    links 는 리뷰 요청 id → 보관 .md 로 가는 상대 경로(이 PC 의 파일). archive_state 는 보관 폴더 상태 안내.
    """
    links = links or {}
    ev = st["events"]
    el = st["elapsed"]
    stat = lambda v, label: f'<div class="stat"><b>{v}</b><span>{_e(label)}</span></div>'  # noqa: E731
    pct = lambda x: "-" if x is None else f"{x:.0%}"  # noqa: E731
    stats = "".join([
        stat(_e(ev.get("query", 0)), "리뷰 요청"), stat(_e(ev.get("followup", 0)), "후속 질문"),
        stat(_e(ev.get("visit", 0)), "첫 화면 접속"), stat(pct(st["done_rate"]), "보고서 완성 비율"),
        stat(_sec(el["median"]) if el["n"] else "-", "리뷰 응답 시간 중앙값"), stat(pct(st["change_rate"]), "변경 요청 결론 비율"),
    ])
    span = len(st["daily"])
    legend = '<div class="legend"><span><i style="background:#3182f6"></i>리뷰</span><span><i style="background:#64a8ff"></i>후속 질문</span></div>'
    daily = _bars_svg([(d[5:], [q, f]) for d, q, f, _ in st["daily"]], ("#3182f6", "#64a8ff"), every=max(1, span // 14))
    hourly = _bars_svg([(f"{h:02d}", [v]) for h, v in enumerate(st["hourly"])], ("#3182f6",), every=3, height=110)
    outcomes = _table([(OUTCOME_LABELS.get(k, k), v) for k, v in st["outcomes"]], ("결과", "건수"))
    verdicts = _table(st["verdicts"], ("결론", "건수"))
    fa = st["findings_avg"]
    findings = ("<table><tr><th>등급</th><th class='n'>보고서당 평균</th></tr>" + "".join(
        f"<tr><td>{_e(g)}</td><td class='n'>{fa[g]:.1f}건</td></tr>" for g in GRADES) + "</table>") if fa else '<p class="muted">기록 없음</p>'

    def dist_row(label: str, target: Any, d: dict[str, Any], cap: str = "상한 60분") -> str:
        goal = _e(_sec(target)) if target else cap
        if not d["n"]:
            return f"<tr><td>{_e(label)}</td><td class='n'>0</td><td class='n'>-</td><td class='n'>-</td><td class='n'>-</td><td class='muted'>{goal}</td></tr>"
        over = target and d["p90"] > target
        return (f"<tr><td>{_e(label)}</td><td class='n'>{d['n']}</td><td class='n'>{_sec(d['median'])}</td>"
                f"<td class='n{' bad' if over else ''}'>{_sec(d['p90'])}</td><td class='n'>{_sec(d['max'])}</td><td class='muted'>{goal}</td></tr>")

    perf = ("<div class='scroll'><table><tr><th>변경 파일 수</th><th class='n'>건수</th><th class='n'>중앙값</th><th class='n'>상위 10%</th><th class='n'>최대</th><th>목표</th></tr>"
            + "".join(dist_row(label, t, d) for label, t, d in st["buckets"])
            + dist_row("후속 질문(답변)", None, st["elapsed_followup"], "상한 10분") + "</table></div>")
    security = (f'<table><tr><th>항목</th><th class="n">건수</th></tr><tr><td>공격·지침 빼내기 차단</td><td class="n">{st["blocked"]}</td></tr>'
                f'<tr><td>잠긴 리뷰에 들어온 요청</td><td class="n">{st["locked"]}</td></tr>'
                f'<tr><td>분당 요청 제한(429)</td><td class="n">{sum(v for _, v in st["rate_limited"])}</td></tr></table>')
    users = ""
    if st["users"] is not None:
        rows = "".join(f"<tr><td>{_e(u['who'])}</td><td>{_e(u['name'])}</td><td class='mono'>{_e(u['ip'])}</td><td class='n'>{u['query']}</td>"
                       f"<td class='n'>{u['followup']}</td><td class='muted'>{_e(u['last'].replace('T', ' '))}</td></tr>" for u in st["users"])
        users = _section("사용자별", "<div class='scroll'><table><tr><th>메일</th><th>이름</th><th>IP</th><th class='n'>리뷰</th><th class='n'>후속</th><th>마지막 사용</th></tr>"
                         + (rows or "<tr><td colspan='6' class='muted'>기록 없음</td></tr>") + "</table></div>",
                         "메일·이름은 폴더의 git 설정에서 요청자가 보낸 자기 신고 값입니다. 인증된 신원이 아닙니다.")
    reviews = _section("리뷰 목록", _reviews_table(st["reviews"], links, max_reviews),
                       "최근 순입니다. <b>보관</b>의 ‘열기’는 이 PC 의 리뷰 보관 파일(.md)을 읽기 좋게 그린 보기 페이지(리포트 옆 archive/ 폴더)를 엽니다. 보관 기록에는 IP·메일·diff 가 그대로 들어 있습니다. "
                       + _e(archive_state), right=f"보관 연결 {sum(1 for rv in st['reviews'] if rv['rid'] in links)}건")
    file_list = ", ".join(_e(f) for f in files) or "없음"
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<meta name="robots" content="noindex"><title>접속 리포트 {_e(st['start'])} ~ {_e(st['end'])}</title><style>{_CSS}</style></head>
<body>
<header class="app-bar"><div class="app-bar__in"><span class="brand">{_MARK}코드 리뷰·변경 영향평가</span>{_badge('관리자 · 접속 리포트', 'blue')}</div></header>
<main class="container">
<div class="top"><h1 class="top__title">접속 리포트</h1><p class="top__sub">기간 {_e(st['start'])} ~ {_e(st['end'])} · 만든 시각 {_e(generated)}</p></div>
<section class="card" style="padding:0"><div class="notice">{_badge('관리자용', 'red')}<p>사용 기록이 들어 있으니 공유에 주의하세요. 이 파일은 로그를 읽어 만든 사본이며 서버에 올리지 않습니다.</p></div></section>
<div class="stats">{stats}</div>
{_section('일별 요청', daily, right=legend)}
{_section('시간대별 요청', hourly, '리뷰와 후속 질문을 합친 건수입니다.')}
<div class="grid2">{_section('리뷰 결과', outcomes)}{_section('결론과 지적', verdicts + "<div style='height:12px'></div>" + findings)}</div>
{_section('응답 시간', perf, '보고서가 완성된 리뷰 기준입니다. 상위 10% 값이 목표(SERVICE.md §5)를 넘으면 붉게 표시합니다.')}
{reviews}
<div class="grid2">{_section('레포', _table(st['repos'], ('레포', '리뷰')))}{_section('브랜치', _table(st['branches'], ('브랜치', '리뷰')))}</div>
<div class="grid2">{_section('후속 질문', _table([(FOLLOWUP_LABELS.get(k, k), v) for k, v in st['followup_reasons']], ('처리', '건수')))}{_section('차단·제한', security + "<div style='height:12px'></div>" + _table(st['rate_limited'], ('분당 제한 경로', '건수')))}</div>
{_section('모델', _table(st['models'], ('공급자 · 모델', '리뷰')))}
{users}
<footer>읽은 로그: {file_list} · 읽지 못한 줄 {bad}개<br>
본문 상한 초과(413)·형식 오류(422)는 앞단에서 거절되어 접속 로그에 남지 않으므로 이 리포트에 없습니다.</footer>
</main></body></html>
"""


def check_output(out: Path) -> Path:
    """리포트 파일 경로를 확인한다. 서버가 공개하는 frontend/ 안이거나 .html 이 아니면 ValueError."""
    p = out.expanduser().resolve()
    front = FRONTEND_DIR.resolve()
    if p == front or front in p.parents:
        raise ValueError(f"서버가 공개하는 폴더({front}) 안에는 리포트를 만들 수 없습니다")
    if p.suffix.lower() not in (".html", ".htm"):
        raise ValueError("리포트 파일 이름은 .html 로 끝나야 합니다")
    return p


_ARCHIVE_NAME = re.compile(r"^\d{8}-\d{6}(?:-\d+)?_(.+)\.md$")

_MD_CSS = """
.md{font-size:15px;line-height:22.5px;color:var(--grey800);overflow-wrap:break-word}
.md p{margin:8px 0}.md ul{margin:8px 0;padding-left:20px}.md li{margin:6px 0}
.md h1{font-size:20px;line-height:28px;margin:4px 0 12px;color:var(--grey900)}
.md h2{font-size:17px;line-height:25.5px;margin:28px 0 8px;padding-top:20px;border-top:1px solid var(--grey100);color:var(--grey800)}
.md h3,.md h4,.md h5,.md h6{margin:16px 0 4px;font-size:15px;line-height:22.5px;font-weight:700;color:var(--grey900)}
.md code{padding:1px 6px;border-radius:6px;background:var(--grey100);font-family:var(--mono);font-size:13px;color:var(--grey800)}
.md pre.code{margin:8px 0;padding:12px 0;border-radius:12px;background:var(--grey100);overflow-x:auto;font-size:12.5px;line-height:19px}
.md pre.code code{padding:0;background:none;display:block;min-width:max-content}
.md .ln{display:block;padding:0 14px;white-space:pre}.md .ln.add{background:rgba(3,178,108,.1);color:var(--green-ink)}
.md .ln.del{background:rgba(240,68,82,.1);color:var(--red-ink)}.md .ln.hunk{color:var(--blue-ink)}.md .ln.meta{color:var(--grey600);font-weight:600}
.md blockquote{margin:8px 0;padding:8px 14px;border-left:3px solid var(--grey300);background:var(--grey50);border-radius:0 10px 10px 0;color:var(--grey700)}
.md table{margin:8px 0}.top__actions{display:flex;gap:16px;margin-top:6px}
"""


def find_archives(archive_dir: Path, request_ids: Iterable[str]) -> tuple[dict[str, Path], str]:
    """리뷰 요청 id → 보관 .md 파일과 상태 안내.

    보관 파일 이름은 `<시각>_<id>.md`(id 의 특수문자는 `_`)이다(src/ops/access_log.archive_review).
    """
    if not archive_dir.is_dir():
        return {}, "보관 폴더가 없습니다(REVIEW_ARCHIVE 가 꺼져 있었으면 연결할 파일이 없습니다)."
    by_safe: dict[str, Path] = {}
    for p in sorted(archive_dir.glob("*.md")):
        m = _ARCHIVE_NAME.match(p.name)
        if m:
            by_safe.setdefault(m.group(1), p)
    found = {rid: by_safe[_SAFE_ID.sub("_", rid)] for rid in request_ids if rid and _SAFE_ID.sub("_", rid) in by_safe}
    return found, ""


def _href(target: Path, from_dir: Path) -> str:
    """from_dir 에 있는 HTML 에서 target 으로 가는 링크(상대 경로, 드라이브가 다르면 file:// 주소)."""
    try:
        return quote(Path(os.path.relpath(target.resolve(), from_dir.resolve())).as_posix(), safe="/.-_~")
    except ValueError:
        return target.resolve().as_uri()


def viewer_page(markdown: str, title: str, back_href: str, raw_href: str, generated: str) -> str:
    """보관 .md 한 건을 렌더링한 보기 페이지. 리포트와 같은 모양이고 외부 자원·스크립트가 없다."""
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<meta name="robots" content="noindex"><title>{_e(title)}</title><style>{_CSS}{_MD_CSS}</style></head>
<body>
<header class="app-bar"><div class="app-bar__in"><span class="brand">{_MARK}코드 리뷰·변경 영향평가</span>{_badge('관리자 · 리뷰 보관', 'blue')}</div></header>
<main class="container">
<div class="top"><h1 class="top__title">리뷰 보관 기록</h1><p class="top__sub">{_e(title)} · 리포트를 만든 {_e(generated)} 시점의 사본</p>
<div class="top__actions"><a class="link" href="{_e(back_href)}">← 접속 리포트</a><a class="link" href="{_e(raw_href)}">원본 .md</a></div></div>
<section class="card" style="padding:0"><div class="notice">{_badge('관리자용', 'red')}<p>접속 IP·메일·diff 가 그대로 들어 있습니다. 공유에 주의하세요.</p></div></section>
<section class="card"><div class="md" style="padding:24px var(--gutter) 8px">{render_markdown(markdown)}</div></section>
</main></body></html>
"""


def build_report(start: date, end: date, out: Path | None = None, by_user: bool = False, raw_identity: bool = False,
                 settings: Settings | None = None, max_reviews: int = 300) -> tuple[Path, dict[str, Any], LogData]:
    """로그를 읽어 리포트 HTML 을 쓰고 (경로, 집계, 읽은 로그) 를 돌려준다.

    리뷰 목록에 보이는 리뷰 중 보관 파일이 있는 것은 리포트 옆 `archive/` 에 렌더링한 보기 페이지를 만들어 링크한다
    (보관 원본은 읽기만 한다. 보기 페이지는 리포트를 만들 때마다 새로 쓴다).
    """
    if end < start:
        raise ValueError("끝 날짜가 시작 날짜보다 앞입니다")
    s = settings or get_settings()
    log_dir = Path(s.log_dir)
    target = check_output(out or log_dir / "reports" / f"access-{start.isoformat()}_{end.isoformat()}.html")
    data = read_logs(log_dir, start, end)
    st = aggregate(data.rows, start, end, by_user=by_user, raw_identity=raw_identity)
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    archives, state = find_archives(Path(s.review_archive_dir), [rv["rid"] for rv in st["reviews"][:max_reviews]])
    view_dir = target.parent / "archive"
    links: dict[str, str] = {}
    for rid, src in archives.items():
        try:
            text = src.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        page = view_dir / f"{src.stem}.html"
        view_dir.mkdir(parents=True, exist_ok=True)
        page.write_text(viewer_page(text, src.name, _href(target, view_dir), _href(src, view_dir), generated), encoding="utf-8")
        links[rid] = _href(page, target.parent)
    html = render_html(st, data.files, data.bad, generated, links, state, max_reviews)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    return target, st, data
