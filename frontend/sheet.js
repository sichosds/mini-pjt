// 화면 가운데에 뜨는 넓은 창(시트). 근거 보기·PR 메시지처럼 내용이 긴 보조 화면에 쓴다.
// 뒤는 검정 20%로 덮고, Esc·바깥 누르기·닫기 버튼으로 닫힌다. Tab 은 창 안에서만 돈다. 다른 모듈에 기대지 않는다.

/** 시트를 연다. content 는 노드, footer 는 노드 배열(없으면 바닥 줄이 없다). {close} 를 돌려준다. */
export function openSheet({ title, subtitle = "", content, footer = [], onClose }) {
  const prev = document.activeElement;
  const dim = document.createElement("div");
  dim.className = "dialog-dim";
  const box = document.createElement("div");
  box.className = "sheet";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", "true");
  const uid = "sh" + Math.random().toString(36).slice(2, 8);
  box.setAttribute("aria-labelledby", uid);

  const head = document.createElement("div");
  head.className = "sheet__head";
  const titles = document.createElement("div");
  titles.className = "sheet__titles";
  const h = document.createElement("h2");
  h.className = "sheet__title"; h.id = uid; h.textContent = title;
  titles.append(h);
  if (subtitle) { const p = document.createElement("p"); p.className = "sheet__sub"; p.textContent = subtitle; titles.append(p); }
  const x = document.createElement("button");
  x.type = "button"; x.className = "sheet__close"; x.setAttribute("aria-label", "닫기");
  x.innerHTML = '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';
  head.append(titles, x);

  const body = document.createElement("div");
  body.className = "sheet__body";
  body.append(content);
  box.append(head, body);
  if (footer.length) {
    const foot = document.createElement("div");
    foot.className = "sheet__foot";
    footer.forEach((f) => foot.append(f));
    box.append(foot);
  }

  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    document.removeEventListener("keydown", onKey, true);
    dim.remove(); box.remove();
    document.body.classList.remove("sheet-open");
    if (prev && prev.focus) prev.focus({ preventScroll: true });
    if (onClose) onClose();
  };
  function onKey(e) {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); return; }
    if (e.key !== "Tab") return;
    const f = [...box.querySelectorAll('button, [href], input, textarea, select, [tabindex]:not([tabindex="-1"])')].filter((n) => !n.disabled && n.offsetParent !== null);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && (document.activeElement === first || !box.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
  x.addEventListener("click", close);
  dim.addEventListener("click", close);
  document.addEventListener("keydown", onKey, true);
  document.body.classList.add("sheet-open");
  document.body.append(dim, box);
  x.focus();
  return { close, box };
}
