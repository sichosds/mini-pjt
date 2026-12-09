// 2단계(변경 확인): 감지된 repo·SHA·변경 파일을 보여 주고, 리뷰 요청을 준비해 result.html 로 넘어간다.
import { requireSession, setItem, removeItem } from "./store.js";
import { renderStepper, button, mountBottomCTA } from "./ui.js";
import { esc } from "./render.js";

const $ = (id) => document.getElementById(id);
renderStepper($("stepper"), 1);

const STATUS = { added: ["추가", "green"], modified: ["수정", "blue"], deleted: ["삭제", "red"] };

function render(s) {
  const n = s.entries.length;
  const add = s.entries.reduce((a, e) => a + e.added, 0);
  const del = s.entries.reduce((a, e) => a + e.removed, 0);
  const cnt = (st) => s.entries.filter((e) => e.status === st).length;

  $("title").textContent = n ? `변경된 파일 ${n}개를\n찾았어요` : "변경된 내용이\n없어요";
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
    d.innerHTML = `<span class="badge badge--small badge--weak ${info ? "badge--elephant" : "badge--yellow"}">${info ? "참고" : "주의"}</span><span>${esc(text)}</span>`;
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
      `<span class="badge badge--small badge--weak badge--${color}">${label}</span>` +
      `<div class="list-row__contents"><div class="list-row__top list-row__path">${esc(slash >= 0 ? e.path.slice(slash + 1) : e.path)}</div>` +
      (slash >= 0 ? `<div class="list-row__bottom">${esc(e.path.slice(0, slash))}</div>` : "") +
      (e.binary ? `<div class="list-row__bottom">바이너리 파일 · 변경 사실만 전달해요</div>` : "") + `</div>` +
      (e.binary ? "" : `<div class="list-row__right"><span class="add">+${e.added}</span><span class="del">−${e.removed}</span></div>`);
    list.append(row);
  });

  $("diff-preview").textContent = s.diffText.slice(0, 20000) + (s.diffText.length > 20000 ? "\n… (이하 생략, 전체는 서버로 전송돼요)" : "");
}

async function request(s) {
  s.repoUrl = $("in-repo").value.trim();
  s.headSha = $("in-sha").value.trim();
  await setItem("session", s);
  await setItem("job", { status: "queued" });
  location.href = "result.html";
}

(async () => {
  const s = await requireSession();
  if (!s) return;
  render(s);
  mountBottomCTA($("cta"), [
    button({ label: "다시 선택", variant: "weak", color: "dark", onClick: async () => { await removeItem("session"); await removeItem("job"); location.href = "index.html"; } }),
    button({ label: "리뷰 요청", onClick: () => request(s) }),
  ]);
})();
