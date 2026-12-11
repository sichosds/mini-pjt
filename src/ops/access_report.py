"""접속 로그 리포트(관리자용, SERVICE.md 정책 10): `LOG_DIR/access-*.jsonl` 을 읽어 집계하고 HTML 파일 하나로 만든다.

- 웹으로 노출하지 않는다. 서버 PC 에서 관리자가 `scripts/access_report.py` 로 실행하고, 결과 파일만 로컬에 남는다.
  서버가 공개하는 `frontend/` 안에는 쓰지 않는다.
- 로그는 읽기만 한다(지우거나 고치지 않는다).
- 기본 리포트는 집계만 담는다(IP·메일·이름 없음). 사용자별 표는 `by_user=True` 일 때만, 그때도 가린 값으로 보인다
  (원문은 `raw_identity=True`). 메일·이름은 요청자가 보낸 자기 신고 값이라 인증된 신원이 아니다.
- 로그의 문자열(브랜치·레포 주소·이름 등)은 요청자가 보낸 값이므로 HTML 에 넣기 전에 모두 이스케이프한다.
- HTML 은 외부 자원(CDN·스크립트·폰트)을 불러오지 않는다. 차트는 SVG·CSS 로 그린다.
"""
from __future__ import annotations

import json
import math
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any, Iterable

from src.core.settings import FRONTEND_DIR, Settings, get_settings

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
            if out == "done" and isinstance(r.get("findings"), dict):
                done_with_findings += 1
                for g in GRADES:
                    v = r["findings"].get(g, 0)
                    findings_sum[g] += v if isinstance(v, int) else 0
        elif ev == "followup":
            fu_reasons[str(r.get("reason", "unknown"))] += 1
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
    }
    if by_user:
        result["users"] = sorted(
            ({**u, "ip": ", ".join(sorted(x for x in u["ip"] if x))} for u in users.values()),
            key=lambda u: (-(u["query"] + u["followup"]), u["who"]))
    return result


# ── HTML ──

_CSS = """
:root{--fg:#1d2430;--muted:#667085;--line:#e4e7ec;--bg:#f7f8fa;--card:#fff;--a:#3563e9;--b:#9db4f5;--warn:#c4320a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif}
main{max-width:1080px;margin:0 auto;padding:28px 20px 60px}h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:32px 0 12px}
.sub{color:var(--muted);margin:0 0 16px}.note{background:#fff8e6;border:1px solid #f5d48a;border-radius:8px;padding:10px 14px;margin:0 0 18px;font-size:13px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card b{display:block;font-size:24px;font-variant-numeric:tabular-nums}
.card span{color:var(--muted);font-size:12px}.panel{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:12px;white-space:nowrap}td.n{text-align:right;white-space:nowrap}
.bar{height:8px;background:var(--a);border-radius:4px;min-width:2px}.bad{color:var(--warn);font-weight:600}
.legend{display:flex;gap:14px;font-size:12px;color:var(--muted);margin:0 0 6px}.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:-1px}
svg text{font:11px system-ui,"Malgun Gothic",sans-serif;fill:var(--muted)}footer{margin-top:36px;color:var(--muted);font-size:12px}
"""


def _e(v: Any) -> str:
    return escape(str(v), quote=True)


def _sec(v: float) -> str:
    return f"{v:.0f}초" if v < 120 else f"{v / 60:.1f}분"


def _bars_svg(items: list[tuple[str, list[int]]], colors: tuple[str, ...], every: int = 1, height: int = 150) -> str:
    """세로 누적 막대. items = [(x 라벨, [값1, 값2..])]. 가로 1000 단위로 그려 화면 폭에 비율대로 맞춘다(글자가 늘어나지 않게)."""
    n = max(len(items), 1)
    w, top, left = 1000, 16, 34
    peak = max([sum(v) for _, v in items] + [1])
    bw = (w - left) / n
    parts = [f'<svg viewBox="0 0 {w} {height + top + 26}" width="100%" role="img">']
    for frac in (0.5, 1.0):
        y = top + height - frac * height
        parts.append(f'<line x1="{left}" x2="{w}" y1="{y:.1f}" y2="{y:.1f}" stroke="#e4e7ec"/><text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{_e(round(peak * frac))}</text>')
    for i, (label, vals) in enumerate(items):
        x0 = left + i * bw
        y = top + height
        for v, c in zip(vals, colors):
            h = v / peak * height
            if h:
                parts.append(f'<rect x="{x0 + bw * 0.18:.1f}" y="{y - h:.1f}" width="{bw * 0.64:.1f}" height="{h:.1f}" rx="2" fill="{c}"><title>{_e(label)}: {_e(v)}</title></rect>')
            y -= h
        if i % every == 0:
            parts.append(f'<text x="{x0 + bw / 2:.1f}" y="{top + height + 18}" text-anchor="middle">{_e(label)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _table(rows: list[tuple[str, int]], total: int | None = None, head: tuple[str, str] = ("항목", "건수")) -> str:
    if not rows:
        return '<p class="sub">기록 없음</p>'
    total = total or sum(v for _, v in rows) or 1
    peak = max(v for _, v in rows) or 1
    body = "".join(f'<tr><td>{_e(k)}</td><td class="n">{_e(v)}</td><td class="n">{v / total:.0%}</td>'
                   f'<td style="width:35%"><div class="bar" style="width:{v / peak * 100:.0f}%"></div></td></tr>' for k, v in rows)
    return f'<table><tr><th>{_e(head[0])}</th><th class="n">{_e(head[1])}</th><th class="n">비율</th><th></th></tr>{body}</table>'


def render_html(st: dict[str, Any], files: list[str], bad: int, generated: str) -> str:
    """집계 결과를 외부 자원 없는 HTML 한 장으로 만든다. 모든 값은 이스케이프한다."""
    ev = st["events"]
    el = st["elapsed"]
    card = lambda v, label: f'<div class="card"><b>{v}</b><span>{_e(label)}</span></div>'  # noqa: E731
    pct = lambda x: "-" if x is None else f"{x:.0%}"  # noqa: E731
    cards = "".join([
        card(_e(ev.get("query", 0)), "리뷰 요청"), card(_e(ev.get("followup", 0)), "후속 질문"),
        card(_e(ev.get("visit", 0)), "첫 화면 접속"), card(pct(st["done_rate"]), "보고서 완성 비율"),
        card(_sec(el["median"]) if el["n"] else "-", "리뷰 응답 시간 중앙값"), card(pct(st["change_rate"]), "변경 요청 결론 비율"),
    ])
    span = len(st["daily"])
    daily = _bars_svg([(d[5:], [q, f]) for d, q, f, _ in st["daily"]], ("#3563e9", "#9db4f5"), every=max(1, span // 14))
    hourly = _bars_svg([(f"{h:02d}", [v]) for h, v in enumerate(st["hourly"])], ("#3563e9",), every=3, height=110)
    outcomes = _table([(OUTCOME_LABELS.get(k, k), v) for k, v in st["outcomes"]])
    verdicts = _table(st["verdicts"], head=("결론", "건수"))
    fa = st["findings_avg"]
    findings = ("<table><tr><th>등급</th><th class='n'>보고서당 평균</th></tr>" + "".join(
        f"<tr><td>{_e(g)}</td><td class='n'>{fa[g]:.1f}건</td></tr>" for g in GRADES) + "</table>") if fa else '<p class="sub">기록 없음</p>'

    def dist_row(label: str, target: Any, d: dict[str, Any]) -> str:
        if not d["n"]:
            return f"<tr><td>{_e(label)}</td><td class='n'>0</td><td class='n'>-</td><td class='n'>-</td><td class='n'>-</td><td>{_e(_sec(target)) if target else '상한 60분'}</td></tr>"
        over = target and d["p90"] > target
        return (f"<tr><td>{_e(label)}</td><td class='n'>{d['n']}</td><td class='n'>{_sec(d['median'])}</td>"
                f"<td class='n{' bad' if over else ''}'>{_sec(d['p90'])}</td><td class='n'>{_sec(d['max'])}</td>"
                f"<td>{_e(_sec(target)) if target else '상한 60분'}</td></tr>")

    perf = ("<table><tr><th>변경 파일 수</th><th class='n'>건수</th><th class='n'>중앙값</th><th class='n'>상위 10%</th><th class='n'>최대</th><th>목표</th></tr>"
            + "".join(dist_row(label, t, d) for label, t, d in st["buckets"])
            + dist_row("후속 질문(답변)", None, st["elapsed_followup"]).replace("상한 60분", "상한 10분") + "</table>")
    users = ""
    if st["users"] is not None:
        rows = "".join(f"<tr><td>{_e(u['who'])}</td><td>{_e(u['name'])}</td><td>{_e(u['ip'])}</td><td class='n'>{u['query']}</td>"
                       f"<td class='n'>{u['followup']}</td><td>{_e(u['last'].replace('T', ' '))}</td></tr>" for u in st["users"])
        users = ("<h2>사용자별</h2><div class='panel'><p class='sub'>메일·이름은 폴더의 git 설정에서 요청자가 보낸 자기 신고 값입니다. 인증된 신원이 아닙니다.</p>"
                 "<table><tr><th>메일</th><th>이름</th><th>IP</th><th class='n'>리뷰</th><th class='n'>후속</th><th>마지막 사용</th></tr>"
                 + (rows or "<tr><td colspan='6'>기록 없음</td></tr>") + "</table></div>")
    file_list = ", ".join(_e(f) for f in files) or "없음"
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<meta name="robots" content="noindex"><title>접속 리포트 {_e(st['start'])} ~ {_e(st['end'])}</title><style>{_CSS}</style></head>
<body><main>
<h1>코드 리뷰 서비스 접속 리포트</h1>
<p class="sub">기간 {_e(st['start'])} ~ {_e(st['end'])} · 만든 시각 {_e(generated)}</p>
<div class="note">관리자용 파일입니다. 사용 기록이 들어 있으니 공유에 주의하세요. 이 파일은 로그를 읽어 만든 사본이며 서버에 올리지 않습니다.</div>
<div class="cards">{cards}</div>
<h2>일별 요청</h2><div class="panel"><div class="legend"><span><i style="background:#3563e9"></i>리뷰</span><span><i style="background:#9db4f5"></i>후속 질문</span></div>{daily}</div>
<h2>시간대별 요청(리뷰+후속)</h2><div class="panel">{hourly}</div>
<h2>리뷰 결과</h2><div class="grid2"><div class="panel">{outcomes}</div><div class="panel">{verdicts}<h2 style="margin-top:18px">등급별 지적</h2>{findings}</div></div>
<h2>응답 시간(보고서가 완성된 리뷰)</h2><div class="panel">{perf}<p class="sub">상위 10% 값이 목표를 넘으면 붉게 표시합니다. 목표는 SERVICE.md §5 기준입니다.</p></div>
<h2>레포·브랜치</h2><div class="grid2"><div class="panel">{_table(st['repos'], head=('레포', '리뷰'))}</div><div class="panel">{_table(st['branches'], head=('브랜치', '리뷰'))}</div></div>
<h2>후속 질문</h2><div class="grid2"><div class="panel">{_table([(FOLLOWUP_LABELS.get(k, k), v) for k, v in st['followup_reasons']], head=('처리', '건수'))}</div>
<div class="panel"><table><tr><th>항목</th><th class="n">건수</th></tr><tr><td>공격·지침 빼내기 차단</td><td class="n">{st['blocked']}</td></tr>
<tr><td>잠긴 리뷰에 들어온 요청</td><td class="n">{st['locked']}</td></tr>
<tr><td>분당 요청 제한(429)</td><td class="n">{sum(v for _, v in st['rate_limited'])}</td></tr></table>
<h2 style="margin-top:18px">분당 제한 경로</h2>{_table(st['rate_limited'], head=('경로', '건수'))}</div></div>
<h2>모델</h2><div class="panel">{_table(st['models'], head=('공급자 · 모델', '리뷰'))}</div>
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


def build_report(start: date, end: date, out: Path | None = None, by_user: bool = False, raw_identity: bool = False,
                 settings: Settings | None = None) -> tuple[Path, dict[str, Any], LogData]:
    """로그를 읽어 리포트 HTML 을 쓰고 (경로, 집계, 읽은 로그) 를 돌려준다."""
    if end < start:
        raise ValueError("끝 날짜가 시작 날짜보다 앞입니다")
    s = settings or get_settings()
    log_dir = Path(s.log_dir)
    target = check_output(out or log_dir / "reports" / f"access-{start.isoformat()}_{end.isoformat()}.html")
    data = read_logs(log_dir, start, end)
    st = aggregate(data.rows, start, end, by_user=by_user, raw_identity=raw_identity)
    html = render_html(st, data.files, data.bad, datetime.now().strftime("%Y-%m-%d %H:%M"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    return target, st, data
