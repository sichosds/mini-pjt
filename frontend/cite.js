// 리뷰 글 속 근거 인용을 눌러 볼 수 있게 한다.
//   `app/x.py:140-141` → 서버로 보낸 diff 의 그 줄 주변(없으면 서버가 읽어 온 코드 발췌), `CR-PY-005` → 서버가 가져온 규칙 문서 본문.
// 브라우저에 이미 있는 자료(보낸 diff, 응답의 contexts)만 쓰므로 서버를 다시 부르지 않는다.
import { parseRefToken, isDocId, resolvePath } from "./findings.js";
import { openSheet } from "./sheet.js";

function node(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

const CONTEXT = 3; // 인용한 줄 위아래로 더 보여 줄 줄 수

/** diff hunk 한 덩어리를 줄 번호와 함께 그린다. 인용한 줄은 강조한다. */
function hunkEl(h, ref) {
  const box = node("div", "code");
  box.append(node("div", "code__hunk", h.header));
  for (const l of h.lines) {
    const row = node("div", "code__row" + (l.k === "+" ? " is-add" : l.k === "-" ? " is-del" : ""));
    if (ref.line && l.newNo != null && l.newNo >= ref.line && l.newNo <= (ref.end || ref.line)) row.classList.add("is-cited");
    row.append(node("span", "code__no", l.newNo != null ? String(l.newNo) : ""), node("span", "code__mark", l.k === " " ? "" : l.k), node("span", "code__text", l.text));
    box.append(row);
  }
  return box;
}

/** 서버가 읽어 온 코드 발췌(`code:경로:시작-끝`, 본문은 "  번호: 코드" 줄)에서 인용 줄 근처만 보여 준다. */
function excerptEl(ctxItem, ref) {
  const box = node("div", "code");
  const lines = String(ctxItem.text).split("\n").map((l) => { const m = l.match(/^\s*(\d+):\s?(.*)$/); return m ? { no: +m[1], text: m[2] } : null; }).filter(Boolean);
  const lo = ref.line ? ref.line - CONTEXT : -Infinity, hi = ref.line ? (ref.end || ref.line) + CONTEXT : Infinity;
  for (const l of lines.filter((x) => x.no >= lo && x.no <= hi)) {
    const row = node("div", "code__row");
    if (ref.line && l.no >= ref.line && l.no <= (ref.end || ref.line)) row.classList.add("is-cited");
    row.append(node("span", "code__no", String(l.no)), node("span", "code__mark", ""), node("span", "code__text", l.text));
    box.append(row);
  }
  return box.children.length ? box : null;
}

/** 코드 인용 한 건의 내용 노드와 제목을 만든다. */
function fileSheet(ref, ctx) {
  const paths = [...ctx.diffIndex.keys()];
  const resolved = resolvePath(ref.path, paths) || ref.path;
  const where = resolved + (ref.line ? ":" + ref.line + (ref.end && ref.end !== ref.line ? "-" + ref.end : "") : "");
  const content = node("div", "cite");
  const file = ctx.diffIndex.get(resolved);
  let shown = false;

  if (file && file.binary) {
    content.append(node("p", "cite__note", "바이너리 파일이라 내용을 보여 드릴 수 없어요."));
    shown = true;
  } else if (file) {
    const lo = ref.line || 0, hi = ref.end || ref.line || 0;
    const hit = file.hunks.filter((h) => !lo || (h.newEnd >= lo - CONTEXT && h.newStart <= hi + CONTEXT));
    if (hit.length) {
      content.append(node("p", "cite__note", "서버로 보낸 변경 내용이에요. 초록은 추가, 빨강은 삭제한 줄이고, 노란 줄이 인용한 줄이에요."));
      hit.forEach((h) => content.append(hunkEl(h, ref)));
      shown = true;
    }
  }
  if (!shown) { // 변경되지 않은 줄이거나 diff 에 없는 파일: 서버가 읽어 온 발췌를 찾는다
    const ex = (ctx.contexts || []).filter((c) => c && String(c.doc_id).startsWith("code:" + resolved + ":"));
    for (const c of ex) {
      const m = String(c.doc_id).match(/:(\d+)-(\d+)$/);
      if (ref.line && m && (ref.line < +m[1] || ref.line > +m[2])) continue;
      const el = excerptEl(c, ref);
      if (el) { content.append(node("p", "cite__note", "서버가 리뷰하면서 읽어 온 코드예요(이번 변경에서 바뀌지 않은 부분)."), el); shown = true; break; }
    }
  }
  if (!shown && file && file.hunks.length) { // 인용 줄이 변경과 멀면 변경 전체를 보여 준다
    content.append(node("p", "cite__note", "인용한 줄은 이번 변경에 포함되지 않았어요. 이 파일에서 바뀐 부분을 보여 드려요."));
    file.hunks.forEach((h) => content.append(hunkEl(h, ref)));
    shown = true;
  }
  if (!shown) {
    content.append(node("p", "cite__note", file ? "이 파일에서 보여 드릴 변경이 없어요." : "이 파일은 이번에 서버로 보낸 변경에 없어요. 서버가 읽은 코드는 브라우저에 남아 있지 않아서 직접 보여 드릴 수 없어요."));
  }
  return { title: where, content };
}

/** 규칙·문서 ID 한 건의 내용. 응답의 contexts 중 doc_id 가 `#ID` 로 끝나는 것을 찾는다. */
function docSheet(id, ctx) {
  const hit = (ctx.contexts || []).find((c) => c && String(c.doc_id).endsWith("#" + id)) || (ctx.contexts || []).find((c) => c && String(c.text).includes(id) && !String(c.doc_id).startsWith("code:"));
  const content = node("div", "cite");
  if (hit) {
    content.append(node("p", "cite__note", `서버가 이 리뷰에서 근거로 가져온 문서예요(${String(hit.doc_id).split("#")[0]}).`), node("pre", "cite__doc", String(hit.text)));
  } else {
    content.append(node("p", "cite__note", "이번 리뷰에서 서버가 가져온 문서 목록에는 이 규칙이 없어요. 서버의 지식 문서(data 폴더)에서 직접 확인해 주세요."));
  }
  return { title: id, content };
}

/** root 안의 인라인 코드 중 근거 인용을 버튼으로 바꾼다. ctx: {diffIndex: Map, contexts: [{doc_id,text}]}. */
export function linkCites(root, ctx) {
  root.querySelectorAll("code").forEach((c) => {
    if (c.closest("pre, button, .sheet") || c.dataset.cite) return;
    const text = c.textContent;
    const ref = parseRefToken(text);
    const doc = !ref && isDocId(text);
    if (!ref && !doc) return;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "cite-link";
    b.dataset.cite = "1";
    b.title = ref ? "눌러서 해당 코드 보기" : "눌러서 규칙 내용 보기";
    b.addEventListener("click", () => {
      const s = ref ? fileSheet(ref, ctx) : docSheet(text.trim(), ctx);
      openSheet({ title: s.title, subtitle: ref ? "근거로 인용된 코드" : "근거로 인용된 규칙", content: s.content });
    });
    c.replaceWith(b);
    b.append(c); // 코드 모양(글꼴·배경)은 그대로 둔다
  });
}
