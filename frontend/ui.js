// 세 페이지가 함께 쓰는 공용 조각: 단계 진행 표시, 버튼, 결과(Result) 블록.
import { esc } from "./render.js";

export const STEPS = ["폴더 열기", "고친 파일 확인", "리뷰 결과"];

/** 단계 진행 표시(compact). activeIndex: 0~2. 트랙 위에 단계 점, 아래에 라벨(첫째 왼쪽·가운데·마지막 오른쪽). */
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

/**
 * 모든 화면 공통 하단 버튼. 본문을 가리지 않도록 흰 바 없이 버튼만 아래쪽에 띄운다(항상 보인다).
 * buttons: button() 결과 배열(0~2개). 비어 있으면 바를 치운다. 두 개면 왼쪽이 보조(weak), 오른쪽이 주 버튼.
 */
export function mountBottomBar(container, buttons) {
  container.replaceChildren();
  container.className = buttons.length ? "cta" : "";
  if (!buttons.length) return;
  const inner = document.createElement("div");
  inner.className = "cta__in";
  const btns = document.createElement("div");
  btns.className = "cta__btns";
  buttons.forEach((b) => btns.append(b));
  inner.append(btns);
  container.append(inner);
}

/**
 * 확인 대화상자. 확인이면 true, 취소(버튼·바깥 누르기·Esc)면 false 로 끝나는 Promise.
 * 되돌릴 수 없는 동작 앞에서 쓰므로 처음 포커스는 취소 버튼에 둔다. Tab 은 두 버튼 사이만 돈다.
 */
export function confirmDialog({ title, description, cancelLabel = "취소", confirmLabel = "확인" }) {
  return new Promise((resolve) => {
    const prev = document.activeElement;
    const dim = document.createElement("div");
    dim.className = "dialog-dim";
    const box = document.createElement("div");
    box.className = "dialog";
    box.setAttribute("role", "alertdialog");
    box.setAttribute("aria-modal", "true");
    const uid = "dlg" + Math.random().toString(36).slice(2, 8);
    box.setAttribute("aria-labelledby", uid + "t");
    box.setAttribute("aria-describedby", uid + "d");
    const body = document.createElement("div");
    body.className = "dialog__body";
    const t = document.createElement("h2");
    t.className = "dialog__title"; t.id = uid + "t"; t.textContent = title;
    const d = document.createElement("p");
    d.className = "dialog__desc"; d.id = uid + "d"; d.textContent = description;
    body.append(t, d);
    const done = (v) => { document.removeEventListener("keydown", onKey, true); dim.remove(); box.remove(); if (prev && prev.focus) prev.focus({ preventScroll: true }); resolve(v); };
    const cancel = button({ label: cancelLabel, variant: "weak", color: "dark", size: "large", onClick: () => done(false) });
    const ok = button({ label: confirmLabel, size: "large", onClick: () => done(true) });
    const row = document.createElement("div");
    row.className = "dialog__btns";
    row.append(cancel, ok);
    box.append(body, row);
    function onKey(e) {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(false); }
      else if (e.key === "Tab") { // 포커스를 대화상자 안에 가둔다
        e.preventDefault();
        (document.activeElement === cancel ? ok : cancel).focus();
      }
    }
    dim.addEventListener("click", () => done(false));
    document.addEventListener("keydown", onKey, true);
    document.body.append(dim, box);
    cancel.focus();
  });
}

// 안내 그림: 이모지는 기기마다 모양·색이 달라서, 같은 선 두께의 SVG 로 바꿔 보여 준다. tone 은 칩 색(warn 빨강, ok 초록, 없으면 회색)
const SVG_OPEN = '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">';
const FIGURES = {
  "⚠️": { tone: "warn", svg: `${SVG_OPEN}<path d="M14 4.6l10.2 17.8a1 1 0 0 1-.9 1.5H4.7a1 1 0 0 1-.9-1.5z"/><path d="M14 11.6v5M14 20.3v.1"/></svg>` },
  "✋": { tone: "", svg: `${SVG_OPEN}<circle cx="14" cy="14" r="10"/><path d="M7 7l14 14"/></svg>` },
  "⏸️": { tone: "", svg: `${SVG_OPEN}<path d="M10.5 8v12M17.5 8v12"/></svg>` },
  "🙌": { tone: "ok", svg: `${SVG_OPEN}<circle cx="14" cy="14" r="10"/><path d="M9.5 14.4l3.2 3.2 5.8-6.2"/></svg>` },
};

/** Result 의 그림 DOM 문자열. 모르는 문자열은 그대로 글자로 보여 준다. */
export function figureHtml(figure) {
  if (!figure) return "";
  const f = FIGURES[figure];
  return `<div class="result__figure"${f && f.tone ? ` data-tone="${f.tone}"` : ""} aria-hidden="true">${f ? f.svg : esc(figure)}</div>`;
}

/** Result 블록(오류·취소·빈 상태). */
export function resultBlock({ figure, title, description, buttonEl }) {
  const d = document.createElement("div");
  d.className = "result";
  d.innerHTML =
    figureHtml(figure) +
    `<h2 class="result__title">${esc(title)}</h2>` +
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

const STAGE_ICON = {
  done: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="12" r="10" fill="#03b26c"/><path d="M7.5 12.4l3 3 6-6.4" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  running: '<svg class="loader loader--tiny" viewBox="0 0 66 66" aria-hidden="true"><circle fill="none" stroke-width="7" stroke-linecap="round" stroke-dasharray="180" stroke-dashoffset="0" cx="33" cy="33" r="30"></circle></svg>',
  pending: '<span class="stage__ring" aria-hidden="true"></span>',
  skipped: '<span class="stage__dash" aria-hidden="true"></span>',
  error: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="12" r="10" fill="#f04452"/><path d="M12 7v6.2M12 16.4v.1" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/></svg>',
};
const STAGE_TEXT = { done: "완료", running: "진행 중", pending: "대기", skipped: "건너뜀", error: "오류" };

/**
 * 서버가 알려 준 진행 단계(stages)를 목록으로 그린다. 상태: done(완료) · running(진행 중) · pending(대기) · skipped(건너뜀) · error(오류).
 * 진행 중인 단계 아래에 detail(도구 호출 횟수 등)을 보여 준다. 모든 문자열은 이스케이프해 넣는다.
 */
export function renderProgress(container, data) {
  const known = (s) => (STAGE_ICON[s] ? s : "pending");
  const running = data.stages.find((s) => s.status === "running");
  container.innerHTML = data.stages.map((s) => {
    const st = known(s.status);
    const detail = st === "running" && data.detail ? `<div class="stage__detail">${esc(data.detail)}</div>` : "";
    const tag = st === "skipped" || st === "error" ? `<span class="badge badge--xsmall badge--weak badge--${st === "error" ? "red" : "elephant"}">${STAGE_TEXT[st]}</span>` : "";
    return `<li class="stage stage--${st}"${st === "running" ? ' aria-current="step"' : ""}><span class="stage__icon">${STAGE_ICON[st]}</span>` +
      `<div class="stage__body"><div class="stage__label">${esc(s.label)}${tag ? " " + tag : ""}<span class="sr-only"> (${STAGE_TEXT[st]})</span></div>${detail}</div></li>`;
  }).join("");
  return running ? running.label : "";
}

/** 잠깐 떴다 사라지는 알림 문구. 화면 아래 가운데, 스크린 리더가 읽어 준다. */
export function showToast(text, ms = 2400) {
  let box = document.getElementById("toast-box");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast-box";
    box.className = "toast-box";
    box.setAttribute("role", "status");
    box.setAttribute("aria-live", "polite");
    document.body.append(box);
  }
  const t = document.createElement("div");
  t.className = "toast";
  t.textContent = text;
  box.replaceChildren(t);
  requestAnimationFrame(() => t.classList.add("is-in"));
  clearTimeout(box._t);
  box._t = setTimeout(() => { t.classList.remove("is-in"); setTimeout(() => t.remove(), 250); }, ms);
}
