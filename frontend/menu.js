// 드롭다운 메뉴: 버튼 아래에 작은 목록을 띄워 하나를 고르게 한다. 바깥을 누르거나 Esc 를 누르면 닫힌다.
// 모양은 메뉴 가이드를 따른다(반경 20, 항목 17/25.5 · 위아래 8 · 좌우 20, 머리글 13/19.5 700 grey500).
import { el } from "./render.js";

let current = null;

export function closeMenu() { if (current) current.close(); }

/**
 * @param {HTMLElement} anchor 메뉴를 붙일 버튼
 * @param {{header?: string, items: Array<{label: string, value: string, selected?: boolean, tone?: "danger"}>, onPick: (value: string) => void}} opts
 */
export function openMenu(anchor, { header, items, onPick }) {
  closeMenu();
  const menu = el("div", { class: "menu", role: "menu", "aria-label": header || "메뉴" });
  if (header) menu.append(el("div", { class: "menu__header" }, header));
  const btns = items.map((it) => {
    const b = el("button", { type: "button", class: "menu__item", role: "menuitem" + (it.selected != null ? "radio" : ""), tabindex: "-1" },
      el("span", { class: "menu__label" }, it.label), it.selected ? el("span", { class: "menu__check", "aria-hidden": "true" }) : null);
    if (it.selected != null) b.setAttribute("aria-checked", String(!!it.selected));
    b.addEventListener("click", () => { close(); onPick(it.value); });
    menu.append(b);
    return b;
  });
  document.body.append(menu);

  // 버튼 아래 오른쪽 끝에 맞춘다. 아래 공간이 모자라면 위로 띄운다. 스크롤해도 버튼을 따라간다.
  const place = () => {
    const a = anchor.getBoundingClientRect();
    if (a.bottom < 0 || a.top > innerHeight) { close(); return; }
    const w = menu.offsetWidth, h = menu.offsetHeight;
    const below = a.bottom + 6 + h <= innerHeight - 8;
    menu.style.left = Math.max(8, Math.min(a.right - w, innerWidth - w - 8)) + "px";
    menu.style.top = (below ? a.bottom + 6 : Math.max(8, a.top - 6 - h)) + "px";
    // 나타날 때 누른 버튼 쪽에서 펼쳐지도록 기준점을 버튼 가운데(가로)와 맞닿은 모서리(세로)에 둔다
    menu.style.transformOrigin = `${Math.max(0, Math.min(w, a.left + a.width / 2 - parseFloat(menu.style.left)))}px ${below ? "0" : "100%"}`;
  };
  place();

  const onDown = (e) => { if (!menu.contains(e.target) && e.target !== anchor && !anchor.contains(e.target)) close(); };
  const onKey = (e) => {
    if (e.key === "Escape") { e.preventDefault(); close(); anchor.focus(); return; }
    const i = btns.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); btns[(i + 1) % btns.length].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); btns[(i - 1 + btns.length) % btns.length].focus(); }
    else if (e.key === "Tab") close();
  };
  function close() {
    menu.remove();
    document.removeEventListener("pointerdown", onDown, true);
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", place);
    window.removeEventListener("scroll", place, true);
    anchor.setAttribute("aria-expanded", "false");
    if (current && current.menu === menu) current = null;
  }
  document.addEventListener("pointerdown", onDown, true);
  document.addEventListener("keydown", onKey, true);
  window.addEventListener("resize", place);
  window.addEventListener("scroll", place, true);
  anchor.setAttribute("aria-expanded", "true");
  current = { menu, close };
  (btns.find((b) => b.getAttribute("aria-checked") === "true") || btns[0]).focus();
  return { close };
}
