// 2단계(변경 확인): 감지된 repo·SHA·변경 파일을 보여 주고, 리뷰 요청을 준비해 result.html 로 넘어간다.
import { requireSession, getItem, setItem, removeItem, clearReviewId } from "./store.js";
import { renderStepper, button, mountBottomBar, confirmDialog, showToast } from "./ui.js";
import { esc } from "./render.js";
import { selectDiff } from "./diff_parse.js";
import { mountReread } from "./reread.js";
import { mountServerStatus } from "./server_status.js";
import { checkServer } from "./api_client.js";

const $ = (id) => document.getElementById(id);
renderStepper($("stepper"), 1);

// 색은 삭제(빨강)에만 쓰고 추가·수정은 회색으로 둔다
const STATUS = { added: ["추가", "elephant"], modified: ["수정", "elephant"], deleted: ["삭제", "red"] };
const MANY = 30; // 이 개수를 넘으면 오래 걸린다고 알려 준다
const selected = new Set(); // 리뷰에 보낼 파일(기본: 전체)
let reqBtn = null;

function render(s) {
  const n = s.entries.length;
  const add = s.entries.reduce((a, e) => a + e.added, 0);
  const del = s.entries.reduce((a, e) => a + e.removed, 0);
  const cnt = (st) => s.entries.filter((e) => e.status === st).length;

  $("title").textContent = n ? `변경된 파일 ${n}개를 찾았어요` : "변경된 내용이 없어요";
  $("title").style.whiteSpace = "pre-line";
  $("sub").textContent = n
    ? `HEAD(${s.headSha.slice(0, 7)}) 대비 +${add} −${del}줄이에요. 폴더 “${s.rootName}”에서 파일 ${s.fileCount}개를 읽었어요.`
    : `HEAD(${s.headSha.slice(0, 7)})와 같은 상태예요. 폴더 “${s.rootName}”에서 파일 ${s.fileCount}개를 읽었어요.`;

  $("in-repo").value = s.repoUrl || "";
  $("in-sha").value = s.headSha;
  $("branch").textContent = s.branch ? `현재 브랜치는 ${s.branch}예요.` : "";

  const w = $("warnings");
  w.replaceChildren();
  const notice = (text, info) => {
    const d = document.createElement("div");
    d.className = "notice" + (info ? " notice--info" : "");
    d.innerHTML = `<span class="badge badge--small badge--weak badge--elephant">${info ? "참고" : "주의"}</span><span>${esc(text)}</span>`;
    w.append(d);
  };
  s.warnings.forEach((m) => notice(m, false));
  if (s.skippedDirs.length) notice(`.gitignore 기준으로 건너뛴 폴더 ${s.skippedDirs.length}개: ${s.skippedDirs.slice(0, 6).join(", ")}${s.skippedDirs.length > 6 ? " 외" : ""}`, true);

  if (!n) {
    $("content").classList.add("hidden");
    $("empty").classList.remove("hidden");
    const d = document.createElement("div");
    d.className = "result";
    d.innerHTML = `<div class="result__figure" aria-hidden="true">🙌</div><h5 class="result__title">리뷰할 변경이 없어요</h5><p class="result__desc">파일을 고친 뒤 다시 선택해 주세요.\n그래도 서버의 응답이 궁금하면 그대로 요청할 수 있어요.</p>`;
    $("empty").replaceChildren(d);
    if (w.children.length) $("empty").append(w);
  } else {
    $("content").classList.remove("hidden");
  }

  $("count").innerHTML = ["added", "modified", "deleted"].filter((k) => cnt(k)).map((k) => `<span class="badge badge--small badge--weak badge--${STATUS[k][1]}">${STATUS[k][0]} ${cnt(k)}</span>`).join(" ");
  const list = $("files");
  list.replaceChildren();
  s.entries.forEach((e, i) => {
    if (i) { const b = document.createElement("div"); b.className = "border-padding24"; list.append(b); }
    const [label, color] = STATUS[e.status];
    const row = document.createElement("div");
    row.className = "list-row";
    const slash = e.path.lastIndexOf("/");
    row.innerHTML =
      `<label class="check-box"><input type="checkbox" data-path="${esc(e.path)}" aria-label="${esc(e.path)} 리뷰에 포함"><span class="check-box__mark" aria-hidden="true"></span></label>` +
      `<span class="badge badge--small badge--weak badge--${color}">${label}</span>` +
      `<div class="list-row__contents"><div class="list-row__top list-row__path">${esc(slash >= 0 ? e.path.slice(slash + 1) : e.path)}</div>` +
      (slash >= 0 ? `<div class="list-row__bottom">${esc(e.path.slice(0, slash))}</div>` : "") +
      (e.binary ? `<div class="list-row__bottom">바이너리 파일 · 변경 사실만 전달해요</div>` : "") + `</div>` +
      (e.binary ? "" : `<div class="list-row__right"><span class="add">+${e.added}</span><span class="del">−${e.removed}</span></div>`);
    list.append(row);
  });
  selected.clear();
  s.entries.forEach((e) => selected.add(e.path));
  list.querySelectorAll("input[data-path]").forEach((box) => {
    box.checked = true;
    box.addEventListener("change", () => { if (box.checked) selected.add(box.dataset.path); else selected.delete(box.dataset.path); refreshSelection(s); });
  });
  $("select-bar").hidden = n < 2;
  $("sel-all").onchange = () => {
    list.querySelectorAll("input[data-path]").forEach((box) => { box.checked = $("sel-all").checked; });
    selected.clear();
    if ($("sel-all").checked) s.entries.forEach((e) => selected.add(e.path));
    refreshSelection(s);
  };
  refreshSelection(s);
}

/** 고른 파일 수·미리보기·요청 버튼 상태를 맞춘다. */
function refreshSelection(s) {
  const n = s.entries.length, k = selected.size;
  const all = $("sel-all");
  all.checked = k === n;
  all.indeterminate = k > 0 && k < n;
  $("sel-count").textContent = `${k}/${n}개 선택`;
  const text = selectDiff(s.diffText, [...selected]);
  $("diff-preview").textContent = text.slice(0, 20000) + (text.length > 20000 ? "\n… (이하 생략, 전체는 서버로 전송돼요)" : "");
  const note = $("select-note");
  if (k > MANY) note.textContent = `파일이 ${MANY}개를 넘으면 리뷰에 시간이 더 걸릴 수 있어요. 필요한 파일만 고르면 줄일 수 있어요.`;
  else if (k && k < n) note.textContent = `고른 ${k}개 파일만 리뷰해요.`;
  else note.textContent = k ? "" : "리뷰할 파일을 하나 이상 골라 주세요.";
  if (reqBtn) reqBtn.disabled = k === 0;
}

async function request(s, hasReview) {
  const srv = await checkServer(); // 오래 걸리는 요청을 보내기 전에 서버가 응답하는지 본다
  if (!srv.ok) {
    const go = await confirmDialog({ title: "서버에 연결할 수 없어요", description: "서버가 꺼져 있거나 주소가 달라서 요청이 실패할 수 있어요. 그래도 요청할까요?", cancelLabel: "취소", confirmLabel: "그래도 요청" });
    if (!go) return;
  }
  if (hasReview) { // 새로 요청하면 지금 리뷰(와 추가 질문)가 새 리뷰로 바뀐다
    const ok = await confirmDialog({ title: "새로 리뷰를 요청할까요?", description: "지금 리뷰 내용과 추가 질문 내용이 사라지고 새 리뷰로 바뀌어요.", confirmLabel: "요청" });
    if (!ok) return;
  }
  s.repoUrl = $("in-repo").value.trim();
  s.headSha = $("in-sha").value.trim();
  s.sentPaths = [...selected];
  await setItem("session", s);
  await setItem("job", { status: "queued" });
  location.href = "result.html";
}

(async () => {
  const s = await requireSession();
  if (!s) return;
  render(s);
  mountServerStatus($("server-status"));
  const job = await getItem("job");
  const hasReview = !!(job && job.status === "done"); // 끝난 리뷰가 이 탭에 남아 있으면 다시 볼 수 있다
  const actions = $("top-actions");
  actions.replaceChildren();
  if (hasReview) actions.append(button({ label: "지난 리뷰 보기", variant: "weak", color: "dark", size: "small", onClick: () => { location.href = "result.html"; } }));
  await mountReread(actions, { hasReview });
  reqBtn = button({ label: "리뷰 요청", onClick: () => request(s, hasReview) });
  reqBtn.disabled = selected.size === 0;
  mountBottomBar($("cta"), [
    button({
      label: "다시 선택", variant: "weak", color: "dark",
      onClick: async () => {
        if (hasReview) {
          const ok = await confirmDialog({ title: "폴더를 다시 선택할까요?", description: "지금 리뷰 내용과 추가 질문 내용이 사라져요.", confirmLabel: "다시 선택" });
          if (!ok) return;
        }
        await removeItem("session"); await removeItem("job"); clearReviewId(); location.href = "index.html";
      },
    }),
    reqBtn,
  ]);
})();
