// 세 페이지가 함께 쓰는 TDS 조각: ProgressStepper, 버튼, 결과(Result) 블록.
import { esc } from "./render.js";

export const STEPS = ["폴더 선택", "변경 확인", "리뷰 결과"];

/** ProgressStepper(compact). activeIndex: 0~2. 트랙 위에 단계 점, 아래에 라벨(첫째 왼쪽·가운데·마지막 오른쪽). */
export function renderStepper(container, activeIndex) {
  const n = STEPS.length;
  const pos = (i) => `calc(${i / (n - 1)} * (100% - 8px))`;
  container.className = "stepper";
  container.setAttribute("role", "group");
  container.setAttribute("aria-label", `총 ${n} 단계 중 ${activeIndex + 1}번째: ${STEPS[activeIndex]}`);
  container.innerHTML =
    `<div class="stepper__track"><div class="stepper__fill" style="width:calc(${pos(activeIndex)} + 8px)"></div>` +
    STEPS.map((_, i) => `<span class="stepper__dot${i === activeIndex ? " is-active" : ""}" style="left:${pos(i)}"></span>`).join("") +
    `</div><div class="stepper__labels">` +
    STEPS.map((t, i) => `<span class="stepper__label${i === activeIndex ? " is-active" : ""}"${i === activeIndex ? ' aria-current="step"' : ""}>${esc(t)}</span>`).join("") +
    `</div>`;
}

/** 버튼 DOM. opts: {label, variant:"fill"|"weak", color:"primary"|"dark"|"danger", size, block, onClick, href} */
export function button({ label, variant = "fill", color = "primary", size = "xlarge", block = false, onClick, id }) {
  const b = document.createElement("button");
  b.type = "button";
  if (id) b.id = id;
  b.className = `btn btn--${size} btn--${color}${variant === "weak" ? " btn--weak" : ""}${block ? " btn--block" : ""}`;
  b.innerHTML = `<span class="btn__label">${esc(label)}</span><span class="btn__dots" aria-hidden="true"><i></i><i></i><i></i></span>`;
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

/** 로딩 표시(버튼 너비는 그대로, 점 3개가 차례로 움직임). */
export function setLoading(btn, on) {
  btn.classList.toggle("is-loading", on);
  if (on) btn.setAttribute("aria-busy", "true"); else btn.removeAttribute("aria-busy");
}

/** 하단 고정 CTA(BottomCTA). buttons: button() 결과 배열(1개=Single, 2개=Double: 왼쪽 weak, 오른쪽 fill) */
export function mountBottomCTA(container, buttons) {
  container.className = "cta";
  container.replaceChildren();
  const fade = document.createElement("div");
  fade.className = "cta__fade";
  const row = document.createElement("div");
  row.className = "cta__row";
  const inner = document.createElement("div");
  inner.className = "cta__in";
  const btns = document.createElement("div");
  btns.className = "cta__btns";
  buttons.forEach((b) => btns.append(b));
  inner.append(btns);
  row.append(inner);
  container.append(fade, row);
}

/** Result 블록(오류·취소·빈 상태). */
export function resultBlock({ figure, title, description, buttonEl }) {
  const d = document.createElement("div");
  d.className = "result";
  d.innerHTML =
    (figure ? `<div class="result__figure" aria-hidden="true">${esc(figure)}</div>` : "") +
    `<h5 class="result__title">${esc(title)}</h5>` +
    (description ? `<p class="result__desc">${esc(description)}</p>` : "");
  if (buttonEl) d.append(buttonEl);
  return d;
}

/** Loader(SVG 원호 + 라벨). 라벨은 여러 줄을 지원한다. size: small|medium|large */
export function loaderBlock({ label, description, size = "large" }) {
  const d = document.createElement("div");
  d.className = "loader-wrap";
  const text = [label, description].filter(Boolean).join("\n");
  d.innerHTML =
    `<svg class="loader loader--${size}" viewBox="0 0 66 66" role="status" aria-label="${esc(label || "불러오는 중")}"><circle fill="none" stroke-width="6" stroke-linecap="round" stroke-dasharray="180" stroke-dashoffset="0" cx="33" cy="33" r="30"></circle></svg>` +
    (text ? `<div class="loader-wrap__label">${esc(text)}</div>` : "");
  return d;
}

export function fmtElapsed(ms) {
  const s = Math.floor(ms / 1000);
  return String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
}
