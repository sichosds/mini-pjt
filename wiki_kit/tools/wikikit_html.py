"""위키 키트 현황 도구의 HTML 내보내기 공용 부품: 페이지 틀·표·배지·막대·파일 쓰기.

외부 자원(글꼴·스크립트·이미지)을 불러오지 않는 파일 하나로 만들고, 위키·소스에서 온 글자는 모두 이스케이프한다.
기본 저장 위치는 `<위키>/.wiki-kit/reports/`(설치 시 .gitignore 에 들어가 커밋되지 않는다).
"""
from __future__ import annotations

import webbrowser
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence

_CSS = """
:root{--g50:#f9fafb;--g100:#f2f4f6;--g200:#e5e8eb;--g500:#8b95a1;--g600:#6b7684;--g700:#4e5968;--g800:#333d4b;--g900:#191f28;
--blue:#3182f6;--blue-solid:#1b64da;--blue-ink:#1757b8;--red-ink:#b71c2a;--green-ink:#016d43;--yellow-ink:#8f4d00;
--t-blue:rgba(49,130,246,.16);--t-red:rgba(244,67,54,.16);--t-green:rgba(2,162,98,.16);--t-yellow:rgba(255,179,49,.16);--t-grey:rgba(0,23,51,.06);
--paper:#fff;--gutter:24px;
--font:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR",system-ui,sans-serif;
--mono:ui-monospace,"D2Coding",Consolas,monospace}
*{box-sizing:border-box}body{margin:0;background:var(--g100);color:var(--g900);font-family:var(--font);font-size:15px;line-height:1.5;word-break:keep-all;overflow-wrap:anywhere}
h1,h2,p{margin:0}
.app-bar{position:sticky;top:0;z-index:2;background:var(--paper);border-bottom:1px solid var(--g200)}
.app-bar__in{display:flex;align-items:center;gap:10px;max-width:1240px;margin:0 auto;padding:14px 32px;font-size:17px;font-weight:700}
.mark{display:inline-grid;place-items:center;width:32px;height:32px;border-radius:10px;background:var(--blue-solid);color:#fff;font-size:15px}
.container{max-width:1240px;margin:0 auto;padding:0 32px 64px}
.top{padding:16px 0 12px}.top h1{font-size:24px;line-height:32px;color:var(--g800)}.top p{margin-top:2px;font-size:14px;color:var(--g700)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:0 0 20px}
.stat{background:var(--paper);border-radius:20px;padding:18px var(--gutter)}
.stat b{display:block;font-size:26px;line-height:34px;color:var(--g800);font-variant-numeric:tabular-nums}.stat span{font-size:13px;color:var(--g600)}
.card{background:var(--paper);border-radius:20px;padding:0 0 16px;margin:0 0 20px;overflow:hidden}
.card__head{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:24px var(--gutter) 8px}
.card__head h2{font-size:17px;line-height:25.5px;color:var(--g800)}.card__head span{font-size:13px;color:var(--g700)}
.card__desc{padding:0 var(--gutter) 8px;font-size:13px;color:var(--g600)}
.body{padding:0 var(--gutter)}.scroll{overflow:auto;max-height:640px}
table{width:100%;border-collapse:collapse;font-size:14px;line-height:21px;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--g100);vertical-align:top}
th:first-child,td:first-child{padding-left:0}th:last-child,td:last-child{padding-right:0}
th{position:sticky;top:0;background:var(--paper);color:var(--g600);font-weight:600;font-size:13px;white-space:nowrap}
td.n,th.n{text-align:right;white-space:nowrap}tr:last-child td{border-bottom:0}
.mono{font-family:var(--mono);font-size:13px}.muted{color:var(--g600)}
.track{width:160px;height:8px;background:var(--g100);border-radius:40px;overflow:hidden}.fill{height:8px;background:var(--blue);border-radius:40px}
.badge{display:inline-flex;padding:3px 7px;font-size:12px;line-height:18px;font-weight:700;border-radius:11px;white-space:nowrap}
.badge--blue{background:var(--t-blue);color:var(--blue-ink)}.badge--red{background:var(--t-red);color:var(--red-ink)}
.badge--green{background:var(--t-green);color:var(--green-ink)}.badge--yellow{background:var(--t-yellow);color:var(--yellow-ink)}
.badge--grey{background:var(--t-grey);color:var(--g700)}
.group{padding:12px 0;border-bottom:1px solid var(--g100)}.group:last-child{border-bottom:0}
.group h3{margin:0 0 6px;font-size:14px;color:var(--g800)}.group ul{margin:0;padding-left:18px;columns:4 220px;column-gap:24px}.group li{font-family:var(--mono);font-size:13px;line-height:22px}
.empty{padding:8px 0;color:var(--g600);font-size:14px}
footer{padding:4px;font-size:13px;color:var(--g600)}
@media(max-width:640px){.app-bar__in{padding:12px 16px}.container{padding:0 16px 48px}:root{--gutter:20px}}
"""


def e(v: Any) -> str:
    """HTML 이스케이프(따옴표 포함)."""
    return escape(str(v), quote=True)


def badge(text: str, color: str = "grey") -> str:
    return f'<span class="badge badge--{color}">{e(text)}</span>'


def bar(ratio: float) -> str:
    """0~1 비율 막대."""
    pct = max(0.0, min(1.0, ratio)) * 100
    return f'<div class="track" role="img" aria-label="{pct:.0f}%"><div class="fill" style="width:{pct:.1f}%"></div></div>'


def stats(items: Sequence[Sequence[Any]]) -> str:
    """[(숫자, 설명)] → 숫자 카드 줄."""
    return '<div class="stats">' + "".join(f'<div class="stat"><b>{e(v)}</b><span>{e(label)}</span></div>' for v, label in items) + "</div>"


def table(headers: Sequence[str], rows: Iterable[Sequence[str]], numeric: Sequence[int] = ()) -> str:
    """표. headers 는 글자(이스케이프함), rows 의 칸은 이미 만든 HTML 이다(값은 호출하는 쪽에서 e() 로 감싼다)."""
    cls = lambda i: ' class="n"' if i in numeric else ""  # noqa: E731
    head = "".join(f"<th{cls(i)}>{e(h)}</th>" for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(f"<td{cls(i)}>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def card(title: str, inner: str, right: str = "", desc: str = "") -> str:
    head = f'<div class="card__head"><h2>{e(title)}</h2><span>{e(right)}</span></div>'
    d = f'<p class="card__desc">{e(desc)}</p>' if desc else ""
    return f'<section class="card">{head}{d}<div class="body">{inner}</div></section>'


def page(title: str, subtitle: str, body: str, tool: str) -> str:
    """완성된 HTML 문서. 외부 자원을 막는 CSP 를 넣는다."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    return (
        "<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>{e(title)}</title><style>{_CSS}</style></head><body>"
        f'<header class="app-bar"><div class="app-bar__in"><span class="mark" aria-hidden="true">W</span>위키 현황</div></header>'
        f'<main class="container"><div class="top"><h1>{e(title)}</h1><p>{e(subtitle)}</p></div>{body}'
        f"<footer>{e(tool)} · 만든 시각 {e(now)} · 모델을 부르지 않고 위키·소스 git 기록만 읽어 만들었습니다</footer></main></body></html>"
    )


def write_report(root: Path, name: str, html: str, out: Optional[str] = None, open_browser: bool = False) -> Path:
    """HTML 을 저장하고 경로를 돌려준다. out 이 비면 `<위키>/.wiki-kit/reports/<name>.html`."""
    target = Path(out) if out else root / ".wiki-kit" / "reports" / f"{name}.html"
    if not target.is_absolute():
        target = Path.cwd() / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    if open_browser:
        webbrowser.open(target.resolve().as_uri())
    return target


def age_badge(days: int) -> str:
    """추측 나이 배지: 90일 넘으면 빨강, 30일 넘으면 노랑."""
    color = "red" if days > 90 else "yellow" if days > 30 else "grey"
    return badge(f"{days}일", color)


def status_badge(status: str) -> str:
    return badge(status, {"verified": "green", "stale": "red", "draft": "yellow"}.get(status, "grey"))


def group_list(groups: Sequence[Sequence[Any]]) -> str:
    """[(제목, [항목...])] → 묶음 목록."""
    if not groups:
        return '<p class="empty">없음</p>'
    out: List[str] = []
    for title, items in groups:
        out.append(f'<div class="group"><h3>{e(title)} <span class="muted">({len(items)})</span></h3><ul>'
                   + "".join(f"<li>{e(x)}</li>" for x in items) + "</ul></div>")
    return "".join(out)
