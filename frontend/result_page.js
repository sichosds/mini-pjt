// 3단계(리뷰 결과): 서버에 리뷰를 요청하고(타임아웃 없이 최대 60분), 결과(요약·발견 사항·결론, 또는 옛 4섹션)를 보여 준다.
import { requireSession, getItem, setItem, removeItem, getReviewId, setReviewId, clearReviewId } from "./store.js";
import { buildQuestion, postQuery, newRequestId, fetchProgress, requestBytes, MAX_BODY_BYTES } from "./api_client.js";
import { renderAnswer, renderContexts, renderTrace, reviewOverview, overviewBadgesHtml } from "./render.js";
import { initChat } from "./chat_panel.js";
import { renderStepper, button, mountBottomBar, confirmDialog, resultBlock, fmtElapsed, renderProgress } from "./ui.js";
import { selectDiff, indexDiff } from "./diff_parse.js";
import { loadChecks, saveChecks } from "./findings.js";
import { linkCites } from "./cite.js";
import { reviewMarkdown, reviewFileName, copyWithToast, downloadText, openPrSheet } from "./share.js";
import { mountReread } from "./reread.js";
import { notifySupported, notifyEnabled, enableNotify, disableNotify, setTabTitle, announceDone } from "./notify.js";

const $ = (id) => document.getElementById(id);
renderStepper($("stepper"), 2);
const chat = initChat({
  panel: $("chat"), layout: $("layout"),
  onExpired: () => { $("sub").textContent += " 추가 질문 기간이 지났어요."; },
});

let session = null;
let controller = null;
let timer = null;
let poller = null; // 진행 단계 조회(2초 간격). 요청이 끝나면 멈춘다

// 리뷰 요청이 진행되는 동안에만 탭 닫기·새로 고침·주소 이동 때 브라우저의 확인창을 띄운다(요청이 조용히 끊기는 것을 막는다).
// 앱 안의 이동 버튼과 취소는 자체 확인이 있으므로 먼저 이 경고를 끈 뒤 움직인다.
const warnLeave = (e) => { e.preventDefault(); e.returnValue = ""; };
const guardLeave = (on) => window[on ? "addEventListener" : "removeEventListener"]("beforeunload", warnLeave);

const goDiff = () => { guardLeave(false); location.href = "diff.html"; };
// 리뷰가 있는 화면에서 변경 확인으로 갈 때는 먼저 알려 준다(거기서 새로 요청하면 지금 리뷰가 사라진다)
const goDiffConfirm = async () => {
  const ok = await confirmDialog({
    title: "변경 확인 화면으로 이동할까요?",
    description: "거기서 리뷰를 다시 요청하면 지금 리뷰와 추가 질문 내용이 사라져요. 요청하기 전에는 ‘지난 리뷰 보기’로 돌아올 수 있어요.",
    confirmLabel: "이동",
  });
  if (ok) goDiff();
};
const goStart = async () => { guardLeave(false); await removeItem("session"); await removeItem("job"); clearReviewId(); location.href = "index.html"; };
const sentPathsOf = () => session.sentPaths || session.entries.map((e) => e.path);

function setHead(title, sub) {
  $("title").textContent = title;
  $("title").style.whiteSpace = "pre-line";
  $("sub").textContent = sub || "";
}

/** 오류·취소·중단 같은 결과 화면(Result). */
function showProblem({ figure, title, description, retry }) {
  stopPolling();
  chat.detach();
  $("answer").replaceChildren();
  $("extras").classList.add("hidden");
  $("sev").replaceChildren();
  $("top-actions").replaceChildren();
  $("tools").replaceChildren();
  setTabTitle("");
  $("status").replaceChildren(resultBlock({
    figure, title, description,
    buttonEl: button({ label: "다시 시도하기", size: "medium", onClick: run }),
  }));
  mountBottomBar($("cta"), [
    button({ label: "변경 확인으로", variant: "weak", color: "dark", onClick: goDiff }),
    button({ label: "처음으로", variant: "weak", color: "dark", onClick: goStart }),
  ]);
  setHead("리뷰를 마치지 못했어요", "");
}

function stopPolling() { if (poller) { poller.stop(); poller = null; } }

/** 리뷰 내보내기 버튼: 복사·저장·PR 메시지. 머리 영역의 버튼 줄 앞쪽에 넣는다. */
function mountTools(job, ctx) {
  const sentCount = sentPathsOf().length;
  const md = () => reviewMarkdown({ answer: job.answer, session, sentCount });
  const btns = [
    button({ label: "리뷰 복사", variant: "weak", color: "dark", size: "small", onClick: () => copyWithToast(md(), "리뷰를") }),
  ];
  btns.push(button({ label: "Markdown 저장", variant: "weak", color: "dark", size: "small", onClick: () => downloadText(reviewFileName(), md()) }));
  btns.push(button({ label: "PR 메시지 만들기", size: "small", onClick: () => openPrSheet({ answer: job.answer, session, sentPaths: sentPathsOf(), checks: ctx.checks }) }));
  $("top-actions").prepend(...btns); // 머리 영역 오른쪽에 둔다(변경 확인으로 버튼 앞)
}

async function showDone(job) {
  clearInterval(timer);
  stopPolling();
  $("status").replaceChildren();
  const reviewId = getReviewId();
  const sentPaths = sentPathsOf();
  const sentEntries = session.entries.filter((e) => sentPaths.includes(e.path));
  setHead("리뷰가 끝났어요", `걸린 시간 ${fmtElapsed(job.elapsedMs || 0)}, 변경 파일 ${sentEntries.length}개를 살펴봤어요.`);
  $("sev").innerHTML = overviewBadgesHtml(reviewOverview(job.answer));
  const checks = loadChecks(reviewId);
  const citeCtx = { diffIndex: indexDiff(selectDiff(session.diffText, session.sentPaths)), contexts: job.contexts || [] };
  const ctx = {
    files: sentEntries, checks,
    onChecksChange: (set) => saveChecks(reviewId, set),
    onDrawn: (root) => linkCites(root, citeCtx),
  };
  renderAnswer($("answer"), job.answer, ctx);
  linkCites($("answer"), citeCtx);
  renderContexts($("contexts"), job.contexts || []);
  renderTrace($("trace"), job.trace || []);
  $("extras").classList.remove("hidden");
  // 하단에는 떠 있는 버튼 하나만 둔다(추가 질문하기: 이 리뷰의 X-Request-Id 가 남아 있을 때만).
  // "변경 확인으로"는 머리 영역으로 옮겼다. 새 리뷰는 위쪽 로고나 "변경 확인으로"에서 시작한다
  const actions = $("top-actions");
  actions.replaceChildren(button({ label: "변경 확인으로", variant: "weak", color: "dark", size: "small", onClick: goDiffConfirm }));
  await mountReread(actions, { hasReview: true });
  mountTools(job, { checks });
  const chatBtn = chat.attach(getReviewId());
  mountBottomBar($("cta"), chatBtn ? [chatBtn] : []);
}

/** "끝나면 알려 주기" 줄. 브라우저가 알림을 지원할 때만 보인다. */
function notifyRow() {
  const row = document.createElement("div");
  row.className = "progress__notify";
  if (!notifySupported()) return row;
  const hint = document.createElement("span");
  hint.className = "progress__notify-hint";
  const b = button({ label: "", variant: "weak", color: "dark", size: "small" });
  const paint = () => {
    const on = notifyEnabled();
    b.querySelector(".btn__label").textContent = on ? "알림 끄기" : "끝나면 알려 주기";
    hint.textContent = on ? "다른 탭을 보고 있어도 끝나면 알려 드려요." : Notification.permission === "denied" ? "브라우저에서 이 사이트의 알림이 막혀 있어요. 탭 제목으로만 알려 드려요." : "";
  };
  b.addEventListener("click", async () => { if (notifyEnabled()) disableNotify(); else await enableNotify(); paint(); });
  paint();
  row.append(b, hint);
  return row;
}

function showRunning(t0, requestId) {
  chat.detach();
  $("top-actions").replaceChildren();
  $("answer").replaceChildren();
  $("tools").replaceChildren();
  $("extras").classList.add("hidden");
  $("sev").replaceChildren();
  setHead("리뷰하고 있어요", "이 탭을 닫지 말아 주세요. 서버 상황에 따라 시간이 달라지며 최대 60분까지 걸릴 수 있어요.");
  const box = document.createElement("div");
  box.className = "progress";
  // 경과 시간은 상단(Top)의 배지 줄에 둔다 — 화면 세로 공간을 단계 목록에 쓰기 위해
  const tm = document.createElement("span");
  tm.className = "badge badge--large badge--weak badge--elephant timer-badge";
  tm.setAttribute("role", "timer");
  tm.setAttribute("aria-label", "경과 시간");
  $("sev").replaceChildren(tm);
  const list = document.createElement("ol");
  list.className = "stages";
  list.setAttribute("aria-label", "리뷰 진행 단계");
  list.hidden = true;
  const live = document.createElement("div"); // 스크린 리더용: 단계가 바뀔 때만 읽어 준다
  live.className = "sr-only";
  live.setAttribute("aria-live", "polite");
  const note = document.createElement("p");
  note.className = "progress__note";
  note.hidden = true;
  const queue = document.createElement("div"); // 대기열에 있을 때만 보인다
  queue.className = "progress__queue";
  queue.hidden = true;
  box.append(queue, list, note, live, notifyRow());
  const tick = () => { tm.textContent = "경과 " + fmtElapsed(performance.now() - t0); };
  tick();
  clearInterval(timer);
  timer = setInterval(tick, 1000);
  $("status").replaceChildren(box);
  mountBottomBar($("cta"), [button({ label: "취소", variant: "weak", color: "dark", onClick: () => controller && controller.abort() })]);
  startPolling(requestId, { list, note, live, queue });
}

/** 2초마다 서버의 진행 상태를 읽어 단계 목록을 갱신한다. 404 는 3번까지는 요청이 아직 도착 전이라 보고 기다리고,
 *  계속 404 이거나 조회가 실패하면 목록 없이 경과 시간만 보여 준다(리뷰 자체에는 영향 없음). */
function startPolling(requestId, { list, note, live, queue }) {
  stopPolling();
  let stopped = false, busy = false, misses = 0, lastRunning = "", lastQueue = -1;
  const ctl = new AbortController();
  const poll = async () => {
    if (stopped || busy) return;
    busy = true;
    try {
      const data = await fetchProgress(requestId, { signal: ctl.signal });
      if (stopped) return;
      if (!data || !data.stages.length) { misses++; if (misses > 3) { list.hidden = true; note.hidden = false; note.textContent = "진행 단계를 불러오지 못해 경과 시간만 보여 드려요."; } return; }
      misses = 0;
      note.hidden = true;
      list.hidden = false;
      // 대기열: 동시 처리 수를 넘으면 서버가 순번을 준다(1 = 다음 차례). 자리가 나면 running 으로 바뀐다.
      const waiting = data.state === "queued";
      queue.hidden = !waiting;
      if (waiting) {
        const text = data.queue_position <= 1 ? "곧 시작합니다. 다음 차례예요." : `앞에 ${data.queue_position - 1}건이 대기 중이에요.`;
        queue.innerHTML = `<span class="badge badge--medium badge--weak badge--elephant">대기 중</span><span class="progress__queue-text"></span>`;
        queue.lastChild.textContent = text;
        if (data.queue_position !== lastQueue) { live.textContent = "대기 중. " + text; lastQueue = data.queue_position; }
      } else lastQueue = -1;
      const running = renderProgress(list, data);
      const counted = data.stages.filter((x) => x.status !== "skipped");
      setTabTitle(waiting ? "⏳ 대기 중" : `(${counted.filter((x) => x.status === "done").length}/${counted.length}) 리뷰 중`);
      if (running && running !== lastRunning) { live.textContent = running + " 단계를 진행하고 있어요."; lastRunning = running; }
    } catch { misses++; } finally { busy = false; }
  };
  const iv = setInterval(poll, 2000);
  const first = setTimeout(poll, 800); // 요청이 서버에 닿은 뒤 첫 조회(바로 부르면 404 가 날 수 있다)
  poller = { stop() { stopped = true; clearInterval(iv); clearTimeout(first); ctl.abort(); } };
}

/** 실패 안내 문구. 서버가 보낸 안내(413·429 등)는 그대로 보여 주고, 연결 실패일 때만 서버 상태 확인을 권한다. */
function problemText(e) {
  const msg = e && e.message ? e.message : String(e);
  if (e && e.status === 429 && e.retryAfter) return `${msg}\n약 ${e.retryAfter}초 뒤에 다시 시도해 주세요.`;
  if (e && (e.serverMessage || e.local)) return msg;
  return msg + "\n서버가 켜져 있는지 확인해 주세요.";
}

async function run() {
  if (controller) return; // 진행 중이면 다시 시도 버튼을 연달아 눌러도 요청을 한 번만 보낸다
  const t0 = performance.now();
  controller = new AbortController();
  guardLeave(true);
  await setItem("job", { status: "running", startedAt: Date.now() });
  const requestId = newRequestId();
  clearReviewId();
  showRunning(t0, requestId);
  try {
    const question = buildQuestion({ repoUrl: session.repoUrl, headSha: session.headSha, branch: session.branch, authorMail: session.authorMail, authorName: session.authorName, diffText: selectDiff(session.diffText, session.sentPaths) });
    const bytes = requestBytes(question);
    if (bytes > MAX_BODY_BYTES) { // 올린 뒤 413 을 받기 전에 미리 알린다
      const err = new Error(`보낼 변경이 ${(bytes / 1048576).toFixed(1)}MB 로 서버 상한(${MAX_BODY_BYTES / 1048576}MB)을 넘어요. 이전 단계에서 리뷰할 파일을 줄이거나(빌드 산출물 등 제외) 나눠서 요청해 주세요.`);
      err.local = true;
      throw err;
    }
    const res = await postQuery(question, { signal: controller.signal, requestId });
    const job = { status: "done", answer: res.answer, contexts: res.contexts, trace: res.trace, elapsedMs: Math.round(performance.now() - t0) };
    await setItem("job", job);
    setReviewId(requestId); // 서버가 후속 질문용으로 보관하는 리뷰의 키
    await showDone(job);
    const ov = reviewOverview(job.answer);
    announceDone("리뷰가 끝났어요", ov.format === "v2" ? `${ov.verdict === "approve" ? "승인" : ov.verdict === "request" ? "변경 요청" : "결과"}, 치명적 ${ov.counts.critical}, 개선사항 ${ov.counts.improve}` : "결과를 확인해 주세요.");
  } catch (e) {
    clearInterval(timer);
    stopPolling();
    setTabTitle("");
    const aborted = e && e.name === "AbortError";
    await setItem("job", { status: aborted ? "cancelled" : "error", error: aborted ? "" : String(e && e.message || e) });
    showProblem(aborted
      ? { figure: "✋", title: "요청을 취소했어요", description: "다시 요청하거나 변경 내용을 다시 확인할 수 있어요." }
      : { figure: "⚠️", title: "다시 시도해 주세요", description: problemText(e) });
  } finally {
    guardLeave(false);
    controller = null;
  }
}

(async () => {
  session = await requireSession();
  if (!session) return;
  const job = await getItem("job");
  if (!job) { location.replace("diff.html"); return; }
  if (job.status === "queued") return run();
  if (job.status === "done") return showDone(job);
  if (job.status === "cancelled") return showProblem({ figure: "✋", title: "요청을 취소했어요", description: "다시 요청하거나 변경 내용을 다시 확인할 수 있어요." });
  if (job.status === "error") return showProblem({ figure: "⚠️", title: "다시 시도해 주세요", description: job.error || "" });
  // running: 요청 중에 페이지를 새로 고쳐 연결이 끊긴 경우. 같은 요청을 자동으로 다시 보내지 않는다(비용·중복 방지).
  showProblem({ figure: "⏸️", title: "요청이 중단됐어요", description: "페이지를 새로 고치면 서버와의 연결이 끊겨요.\n다시 요청해 주세요." });
})();
