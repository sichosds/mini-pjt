"""마크다운 → HTML 조각(관리자 리포트의 리뷰 보관 보기용). 표준 라이브러리만 쓴다.

리뷰 보관 파일(`src/ops/access_log.archive_review`)이 쓰는 문법만 다룬다: 제목(`#`~`######`), 목록(`-`·`*`, 들여쓰기 중첩),
인용(`>`), 코드 울타리(``` · ~~~, `diff` 는 추가·삭제 줄 색), 표(`| a | b |`), 굵게(`**`), 인라인 코드(`` ` ``).
보관 내용은 요청자가 보낸 diff·질문과 모델 답변이라 **모든 글자를 먼저 이스케이프**한 뒤 위 형식만 태그로 바꾼다.
링크·이미지·HTML 태그는 만들지 않는다(글자 그대로 보인다).
"""
from __future__ import annotations

import re
from html import escape

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_ITEM = re.compile(r"^(\s*)[-*]\s+(.*)$")
_FENCE = re.compile(r"^(`{3,}|~{3,})\s*([\w+-]*)\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def inline(text: str) -> str:
    """한 줄 안의 인라인 형식. 인라인 코드 안은 그대로 두고, 밖에서만 굵게를 바꾼다."""
    parts = re.split(r"(`[^`]+`)", text)
    out = []
    for part in parts:
        if len(part) >= 2 and part.startswith("`") and part.endswith("`"):
            out.append(f"<code>{escape(part[1:-1])}</code>")
        else:
            out.append(re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(part)))
    return "".join(out)


def _code_block(lines: list[str], lang: str) -> str:
    rows = []
    for line in lines:
        cls = ""
        if lang == "diff":
            if line.startswith(("+++", "---", "diff --git", "index ")):
                cls = "meta"
            elif line.startswith("@@"):
                cls = "hunk"
            elif line.startswith("+"):
                cls = "add"
            elif line.startswith("-"):
                cls = "del"
        rows.append(f'<span class="ln{" " + cls if cls else ""}">{escape(line) or " "}</span>')
    return f'<pre class="code"><code>{"".join(rows)}</code></pre>'


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def render_markdown(text: str) -> str:
    """마크다운 글을 HTML 조각으로 바꾼다. 결과에는 이 함수가 만든 태그만 있다."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    out: list[str] = []
    para: list[str] = []
    stack: list[int] = []  # 열린 목록의 들여쓰기

    def close_para() -> None:
        if para:
            out.append("<p>" + "<br>".join(inline(x) for x in para) + "</p>")
            para.clear()

    def close_lists() -> None:
        while stack:
            out.append("</li></ul>")
            stack.pop()

    i = 0
    while i < len(lines):
        line = lines[i]
        fence = _FENCE.match(line)
        if fence:
            close_para()
            close_lists()
            mark, lang = fence.group(1), fence.group(2).lower()
            body = []
            i += 1
            while i < len(lines):
                s = lines[i].strip()
                if s and set(s) == {mark[0]} and len(s) >= len(mark):  # 같은 문자로 같은 길이 이상이면 닫는 울타리
                    break
                body.append(lines[i])
                i += 1
            out.append(_code_block(body, lang))
            i += 1
            continue
        if not line.strip():
            close_para()
            close_lists()
            i += 1
            continue
        h = _HEADING.match(line)
        if h:
            close_para()
            close_lists()
            n = len(h.group(1))
            out.append(f"<h{n}>{inline(h.group(2).strip())}</h{n}>")
            i += 1
            continue
        if line.lstrip().startswith(">"):
            close_para()
            close_lists()
            quote = []
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                quote.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append("<blockquote>" + "<br>".join(inline(x) for x in quote) + "</blockquote>")
            continue
        if "|" in line and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            close_para()
            close_lists()
            head = "".join(f"<th>{inline(c)}</th>" for c in _cells(line))
            i += 2
            body = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                body.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in _cells(lines[i])) + "</tr>")
                i += 1
            out.append(f'<div class="scroll"><table><tr>{head}</tr>{"".join(body)}</table></div>')
            continue
        item = _ITEM.match(line)
        if item:
            close_para()
            indent = len(item.group(1).replace("\t", "    "))
            if not stack or indent > stack[-1]:
                out.append("<ul>")
                stack.append(indent)
            else:
                while len(stack) > 1 and indent < stack[-1]:
                    out.append("</li></ul>")
                    stack.pop()
                out.append("</li>")
            out.append("<li>" + inline(item.group(2)))
            i += 1
            continue
        if stack:  # 목록 항목에 이어지는 줄
            out.append("<br>" + inline(line.strip()))
        else:
            para.append(line.strip())
        i += 1
    close_para()
    close_lists()
    return "\n".join(out)
