// 결과 화면의 "추가 질문" 채팅 패널. 서버 호출은 api_client.js 의 fetchFollowup / postFollowup 만 쓴다.
// 로딩이 수 분 걸릴 수 있어 타임아웃을 두지 않는다(서버 상한은 10분).
import { fetchFollowup, postFollowup } from "./api_client.js";
import { mdToHtml, renderContexts, renderTrace } from "./render.js";
import { button, fmtElapsed } from "./ui.js";

const DEFAULT_MAX = 15;
const MAX_LEN = 2000;
const OPEN_LABEL = "추가 질문하기";
const WIDTH_KEY = "chat_width"; // 사용자가 끌어서 정한 채팅 폭(px)을 기억한다
const MIN_W = 340, DEFAULT_W = 420, STEP = 24;
const WIDE = window.matchMedia("(min-width: 860px)"); // 이 폭 이상이면 결과 오른쪽에 나란히, 미만이면 화면 아래쪽에 붙는 패널(리뷰를 위에서 계속 볼 수 있다)

const make = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

/**
 * @param {{panel: HTMLElement, layout: HTMLElement, onExpired?: Function}} o
 *   panel: 채팅 패널 자리, layout: 결과|채팅 2열을 켜고 끄는 래퍼
 */
export function initChat({ panel, layout, onExpired }) {
  let reviewId = "";
  let token = 0; // attach 가 다시 불리면 앞선 비동기 결과는 버린다
  let used = 0, max = DEFAULT_MAX;
  let locked = ""; // 입력을 막은 이유: "" | "expired" | "limit" | "closed"
  let sending = false;
  let tickTimer = null;
  let openBtn = null;

  // ── 패널 뼈대 ──
  panel.className = "chat";
  panel.hidden = true;
  panel.setAttribute("aria-label", "추가 질문");
  const head = make("div", "chat__head");
  const title = make("h2", "chat__title", "추가 질문");
  const turns = make("span", "badge badge--medium badge--weak badge--elephant chat__turns");
  turns.setAttribute("aria-label", "질문 횟수");
  const closeBtn = make("button", "chat__close");
  closeBtn.type = "button";
  closeBtn.setAttribute("aria-label", "채팅 닫기");
  closeBtn.textContent = "✕";
  const sizeBtn = make("button", "chat__size");
  sizeBtn.type = "button";
  sizeBtn.setAttribute("aria-pressed", "false");
  sizeBtn.textContent = "크게";
  head.append(title, turns, sizeBtn, closeBtn);

  const log = make("div", "chat__log");
  log.setAttribute("role", "log");
  log.setAttribute("aria-live", "polite");

  const banner = make("p", "chat__banner");
  banner.hidden = true;

  const form = make("form", "chat__form");
  const input = make("textarea", "chat__input");
  input.rows = 1;
  input.maxLength = MAX_LEN;
  input.placeholder = "질문을 입력하세요";
  input.setAttribute("aria-label", "질문 입력");
  const send = button({ label: "보내기", size: "xlarge" });
  send.type = "submit";
  form.append(input, send);
  const hint = make("p", "chat__hint", "Enter 로 보내고, Shift+Enter 로 줄을 바꿔요.");

  // 왼쪽 경계의 폭 조절 손잡이(넓은 화면에서만 보인다)
  const grip = make("div", "chat__resize");
  grip.setAttribute("role", "separator");
  grip.setAttribute("aria-orientation", "vertical");
  grip.setAttribute("aria-label", "채팅 폭 조절");
  grip.tabIndex = 0;
  grip.title = "끌어서 폭 조절, 두 번 누르면 처음 폭";
  panel.replaceChildren(grip, head, log, banner, form, hint);

  // ── 폭 조절 ──
  const maxWidth = () => Math.max(MIN_W, Math.min(760, layout.clientWidth - 20 - 380)); // 결과 쪽도 최소 380px 는 남긴다
  const clampW = (w) => Math.round(Math.min(maxWidth(), Math.max(MIN_W, w)));
  const currentW = () => panel.getBoundingClientRect().width;
  function setWidth(w, save = true) {
    const v = clampW(w);
    layout.style.setProperty("--chat-w", v + "px");
    autosize(); // 폭이 바뀌면 줄 수도 달라진다
    grip.setAttribute("aria-valuemin", String(MIN_W));
    grip.setAttribute("aria-valuemax", String(maxWidth()));
    grip.setAttribute("aria-valuenow", String(v));
    if (save) { try { localStorage.setItem(WIDTH_KEY, String(v)); } catch { /* 저장 불가면 이번 화면에서만 적용 */ } }
  }
  function resetWidth() {
    layout.style.removeProperty("--chat-w");
    try { localStorage.removeItem(WIDTH_KEY); } catch { /* 무시 */ }
    grip.setAttribute("aria-valuenow", String(DEFAULT_W));
  }
  try { const saved = Number(localStorage.getItem(WIDTH_KEY)); if (saved) layout.style.setProperty("--chat-w", Math.max(MIN_W, saved) + "px"); } catch { /* 무시 */ }
  grip.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const startX = e.clientX, startW = currentW();
    grip.setPointerCapture(e.pointerId);
    document.body.classList.add("chat-resizing");
    const move = (ev) => setWidth(startW + (startX - ev.clientX), false); // 왼쪽으로 끌면 넓어진다
    const up = () => {
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("pointerup", up);
      grip.removeEventListener("pointercancel", up);
      document.body.classList.remove("chat-resizing");
      setWidth(currentW()); // 놓을 때 저장
    };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", up);
    grip.addEventListener("pointercancel", up);
  });
  grip.addEventListener("dblclick", resetWidth);
  grip.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") { e.preventDefault(); setWidth(currentW() + STEP); }
    else if (e.key === "ArrowRight") { e.preventDefault(); setWidth(currentW() - STEP); }
    else if (e.key === "Home") { e.preventDefault(); resetWidth(); }
  });

  // ── 표시 ──
  const renderTurns = () => { turns.textContent = `${used}/${max}`; };
  const scrollDown = () => { log.scrollTop = log.scrollHeight; };

  function addUser(text) {
    const m = make("div", "chat__msg chat__msg--user");
    m.append(make("div", "chat__bubble", text));
    log.append(m);
    scrollDown();
  }
  /** 답변 말풍선. kind: "answer"(정상) | "notice"(범위 밖·오류 안내) */
  function addBot(answer, { kind = "answer", contexts = [], trace = [] } = {}) {
    // notice: 안내(주황), warn: 차단된 질문에 대한 주의(빨강). 둘 다 텍스트로만 넣는다
    const m = make("div", `chat__msg chat__msg--bot${kind !== "answer" ? ` chat__msg--notice chat__msg--${kind}` : ""}`);
    const b = make("div", "chat__bubble");
    if (kind !== "answer") b.textContent = answer;
    else {
      const md = make("div", "md");
      md.innerHTML = mdToHtml(answer);
      b.append(md);
    }
    m.append(b);
    if (contexts.length) { const c = make("div", "chat__more"); renderContexts(c, contexts); b.append(c); }
    if (trace.length) { const t = make("div", "chat__more"); renderTrace(t, trace); b.append(t); }
    log.append(m);
    scrollDown();
    return m;
  }
  function addPending() {
    const m = make("div", "chat__msg chat__msg--bot chat__msg--pending");
    const b = make("div", "chat__bubble");
    const dots = make("span", "typing");
    dots.setAttribute("aria-hidden", "true");
    dots.innerHTML = "<i></i><i></i><i></i>";
    const label = make("span", "typing__label");
    b.append(dots, label);
    m.append(b);
    log.append(m);
    const t0 = performance.now();
    const tick = () => { label.textContent = `답변을 찾고 있어요 (${fmtElapsed(performance.now() - t0)})`; };
    tick();
    clearInterval(tickTimer);
    tickTimer = setInterval(tick, 1000);
    scrollDown();
    return () => { clearInterval(tickTimer); tickTimer = null; m.remove(); };
  }
  function showEmpty() {
    if (log.children.length) return;
    const e = make("p", "chat__empty", "이 리뷰의 발견 사항, 변경한 코드, 제품 규칙에 대해 물어볼 수 있어요.");
    log.append(e);
  }
  const clearEmpty = () => log.querySelector(".chat__empty")?.remove();

  function applyLock() {
    const off = !!locked || sending;
    input.disabled = !!locked;
    send.disabled = off;
    form.classList.toggle("is-locked", !!locked);
    banner.hidden = !locked;
    if (locked === "expired") banner.textContent = "기록이 만료됐어요. 다시 리뷰해 주세요.";
    if (locked === "limit") banner.textContent = `질문은 최대 ${max}번까지 할 수 있어요. 새 리뷰를 요청해 주세요.`;
    if (locked === "closed") banner.textContent = "이 리뷰의 후속 질문이 닫혔어요. 필요하면 새 리뷰를 요청해 주세요.";
    hint.hidden = !!locked;
  }

  function autosize() {
    // 패널이 숨겨져 있으면 scrollHeight 가 0 이라 높이가 0 으로 굳는다 → 보일 때만 계산하고, 아니면 기본 높이로 되돌린다
    input.style.height = "";
    if (panel.hidden) return;
    const h = input.scrollHeight;
    if (h > input.clientHeight) input.style.height = Math.min(h, 160) + "px";
    input.style.overflowY = h > 160 ? "auto" : "hidden";
  }

  // ── 열기·닫기 ──
  function open() {
    if (!reviewId || locked === "expired") return;
    panel.hidden = false;
    layout.classList.add("has-chat");
    document.body.classList.toggle("chat-dock", !WIDE.matches);
    openBtn?.setAttribute("aria-expanded", "true");
    if (openBtn) openBtn.hidden = true; // 떠 있는 버튼이 패널을 가리지 않게 숨긴다(닫기는 패널의 ✕)
    autosize();
    scrollDown();
    if (!input.disabled) input.focus({ preventScroll: true });
  }
  function close() {
    panel.hidden = true;
    layout.classList.remove("has-chat");
    document.body.classList.remove("chat-dock");
    openBtn?.setAttribute("aria-expanded", "false");
    if (openBtn) openBtn.hidden = false;
    openBtn?.focus({ preventScroll: true });
  }
  closeBtn.addEventListener("click", close);
  sizeBtn.addEventListener("click", () => { // 좁은 화면에서만 보인다: 패널 높이를 키웠다 줄였다
    const tall = document.body.classList.toggle("chat-tall");
    sizeBtn.setAttribute("aria-pressed", String(tall));
    sizeBtn.textContent = tall ? "작게" : "크게";
    scrollDown();
  });
  panel.addEventListener("keydown", (e) => { if (e.key === "Escape" && !WIDE.matches) close(); });
  WIDE.addEventListener("change", () => {
    if (panel.hidden) return;
    document.body.classList.toggle("chat-dock", !WIDE.matches);
  });

  // ── 질문 보내기 ──
  async function submit() {
    const q = input.value.trim();
    if (!q || sending || locked) return;
    sending = true;
    clearEmpty();
    addUser(q);
    input.value = "";
    autosize();
    applyLock();
    const stopPending = addPending();
    const mine = token;
    let r = null, err = null;
    try { r = await postFollowup(reviewId, q); } catch (e) { err = e; }
    stopPending();
    sending = false;
    if (mine !== token) return; // 그 사이 다른 리뷰로 바뀜
    if (err) {
      addBot(`답변을 받지 못했어요. ${err.message || err}`, { kind: "notice" });
      input.value = q; autosize(); // 다시 보낼 수 있게 질문을 돌려놓는다
    } else if (r.status === 403) {
      locked = "closed";
      addBot(r.answer || "이 리뷰의 후속 질문이 닫혔어요. 필요하면 새 리뷰를 요청해 주세요.", { kind: "warn" });
    } else if (r.status === 404) {
      locked = "expired";
      addBot(r.answer || "기록이 만료됐어요. 다시 리뷰해 주세요.", { kind: "notice" });
    } else if (r.status === 409) {
      addBot(r.answer || "이전 질문을 아직 처리하고 있어요. 잠시 후 다시 시도해 주세요.", { kind: "notice" });
      input.value = q; autosize();
    } else if (r.status === 429 && r.reason === "rate") {
      // 분당 요청 수 제한: 기다리면 풀리므로 잠그지 않고 질문을 돌려놓는다
      addBot(r.answer || "요청이 너무 잦아요. 잠시 뒤에 다시 보내 주세요.", { kind: "notice" });
      input.value = q; autosize();
    } else if (r.status === 429) {
      locked = "limit";
      used = max = r.maxTurns || max;
      addBot(r.answer || `질문은 최대 ${max}번까지 할 수 있어요. 새 리뷰를 요청해 주세요.`, { kind: "notice" });
    } else if (!r.inScope) {
      // 범위 밖·입력 오류는 안내(주황), 지시 조작 시도(injection)는 주의(빨강). 턴 수는 올리지 않는다
      addBot(r.answer || "이 리뷰와 관련된 질문만 답할 수 있어요.", { kind: r.reason === "injection" ? "warn" : "notice" });
    } else {
      used = r.turn != null ? r.turn : used + 1;
      if (r.maxTurns) max = r.maxTurns;
      addBot(r.answer, { contexts: r.contexts, trace: r.trace });
      if (used >= max) locked = "limit";
    }
    renderTurns();
    applyLock();
    if (!input.disabled) input.focus({ preventScroll: true });
  }
  form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", (e) => {
    // 한글 입력 중(조합 중)의 Enter 는 글자 확정이라 전송하지 않는다
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); submit(); }
  });

  // ── 바깥에서 부르는 함수 ──
  /**
   * 리뷰가 끝났을 때 부른다. 하단 바에 넣을 "추가 질문하기" 버튼을 바로 돌려주고(리뷰 ID 가 없으면 null),
   * 기존 대화는 뒤에서 불러온다. 불러오는 동안 버튼은 비활성이다.
   */
  function attach(id) {
    detach();
    reviewId = id || "";
    if (!reviewId) return null;
    const mine = ++token;
    openBtn = button({ label: OPEN_LABEL, size: "xlarge", id: "btn-chat" });
    openBtn.setAttribute("aria-controls", panel.id || "chat");
    openBtn.setAttribute("aria-expanded", "false");
    openBtn.disabled = true;
    const btn = openBtn;
    (async () => {
      let data = null, failed = false;
      try { data = await fetchFollowup(reviewId); } catch { failed = true; }
      if (mine !== token) return;
      if (!failed && !data) locked = "expired";
      else if (data) {
        used = data.turnsUsed; max = data.maxTurns;
        for (const t of data.turns) { addUser(t.question); addBot(t.answer); }
        if (data.locked) locked = "closed";
        else if (used >= max) locked = "limit";
      }
      // 조회가 실패했으면(네트워크 등) 빈 대화로 시작하고, 질문을 보낼 때 서버가 실제 상태를 알려 준다
      renderTurns();
      showEmpty();
      applyLock();
      if (locked === "expired") { btn.hidden = true; if (onExpired) onExpired(); return; } // 만료: 버튼을 치우고 알림만 남긴다
      btn.disabled = false;
      btn.addEventListener("click", () => (panel.hidden ? open() : close()));
    })();
    return btn;
  }

  /** 리뷰 중이거나 실패했을 때 부른다. 패널과 버튼을 치우고 상태를 비운다. */
  function detach() {
    token++;
    clearInterval(tickTimer); tickTimer = null;
    panel.hidden = true;
    layout.classList.remove("has-chat");
    document.body.classList.remove("chat-dock", "chat-tall");
    log.replaceChildren();
    input.value = ""; autosize();
    reviewId = ""; used = 0; max = DEFAULT_MAX; locked = ""; sending = false; openBtn = null;
    applyLock();
    renderTurns();
  }

  renderTurns();
  applyLock();
  return { attach, detach, open, close };
}
