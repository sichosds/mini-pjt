// 3단계(리뷰 결과): 서버에 리뷰를 요청하고(타임아웃 없이 최대 60분), 결과(요약·발견 사항·결론, 또는 옛 4섹션)를 보여 준다.
import { requireSession, getItem, setItem, removeItem } from "./store.js";
import { buildQuestion, postQuery } from "./api_client.js";
import { renderAnswer, renderContexts, renderTrace, reviewOverview, overviewBadgesHtml } from "./render.js";
import { renderStepper, button, mountBottomCTA, resultBlock, loaderBlock, fmtElapsed } from "./ui.js";

const $ = (id) => document.getElementById(id);
renderStepper($("stepper"), 2);

let session = null;
let controller = null;
let timer = null;

const goDiff = () => { location.href = "diff.html"; };
const goStart = async () => { await removeItem("session"); await removeItem("job"); location.href = "index.html"; };

function setHead(title, sub) {
  $("title").textContent = title;
  $("title").style.whiteSpace = "pre-line";
  $("sub").textContent = sub || "";
}

/** 오류·취소·중단 같은 결과 화면(Result). */
function showProblem({ figure, title, description, retry }) {
  $("answer").replaceChildren();
  $("extras").classList.add("hidden");
  $("sev").replaceChildren();
  $("status").replaceChildren(resultBlock({
    figure, title, description,
    buttonEl: button({ label: "다시 시도하기", size: "medium", onClick: run }),
  }));
  mountBottomCTA($("cta"), [
    button({ label: "변경 확인으로", variant: "weak", color: "dark", onClick: goDiff }),
    button({ label: "처음으로", variant: "weak", color: "dark", onClick: goStart }),
  ]);
  setHead("리뷰를 마치지 못했어요", "");
}

function showDone(job) {
  clearInterval(timer);
  $("status").replaceChildren();
  setHead("리뷰가 끝났어요", `걸린 시간 ${fmtElapsed(job.elapsedMs || 0)} · 변경 파일 ${session.entries.length}개를 살펴봤어요.`);
  $("sev").innerHTML = overviewBadgesHtml(reviewOverview(job.answer));
  renderAnswer($("answer"), job.answer);
  renderContexts($("contexts"), job.contexts || []);
  renderTrace($("trace"), job.trace || []);
  $("extras").classList.remove("hidden");
  mountBottomCTA($("cta"), [
    button({ label: "변경 확인으로", variant: "weak", color: "dark", onClick: goDiff }),
    button({ label: "새 폴더 리뷰", onClick: goStart }),
  ]);
}

function showRunning(t0) {
  $("answer").replaceChildren();
  $("extras").classList.add("hidden");
  $("sev").replaceChildren();
  setHead("리뷰하고 있어요", "서버가 코드를 읽으며 검토하는 중이에요. 변경이 많으면 몇 분 이상 걸릴 수 있어요(최대 60분).");
  const wrap = loaderBlock({ label: "영향 범위를 찾는 중이에요", description: "이 탭을 닫지 말아 주세요." });
  const tm = document.createElement("div");
  tm.className = "timer";
  tm.setAttribute("aria-label", "경과 시간");
  wrap.append(tm);
  const tick = () => { tm.textContent = fmtElapsed(performance.now() - t0); };
  tick();
  clearInterval(timer);
  timer = setInterval(tick, 1000);
  $("status").replaceChildren(wrap);
  mountBottomCTA($("cta"), [button({ label: "취소", variant: "weak", color: "dark", onClick: () => controller && controller.abort() })]);
}

async function run() {
  const t0 = performance.now();
  controller = new AbortController();
  await setItem("job", { status: "running", startedAt: Date.now() });
  showRunning(t0);
  try {
    const question = buildQuestion({ repoUrl: session.repoUrl, headSha: session.headSha, diffText: session.diffText });
    const res = await postQuery(question, { signal: controller.signal });
    const job = { status: "done", answer: res.answer, contexts: res.contexts, trace: res.trace, elapsedMs: Math.round(performance.now() - t0) };
    await setItem("job", job);
    showDone(job);
  } catch (e) {
    clearInterval(timer);
    const aborted = e && e.name === "AbortError";
    await setItem("job", { status: aborted ? "cancelled" : "error", error: aborted ? "" : String(e && e.message || e) });
    showProblem(aborted
      ? { figure: "✋", title: "요청을 취소했어요", description: "다시 요청하거나 변경 내용을 다시 확인할 수 있어요." }
      : { figure: "⚠️", title: "다시 시도해 주세요", description: (e && e.message ? e.message : String(e)) + "\n서버가 켜져 있는지 확인해 주세요." });
  } finally {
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
