// 1단계(폴더 선택): 폴더를 읽어 HEAD 대비 diff 를 만들고 저장한 뒤 diff.html 로 넘어간다.
import { availableSources, fromPicker, fromDrop, fromInput, scanFolder } from "./folder_source.js";
import { buildDiff } from "./git_diff.js";
import { setItem, removeItem } from "./store.js";
import { renderStepper, loaderBlock, resultBlock, button } from "./ui.js";

const $ = (id) => document.getElementById(id);
renderStepper($("stepper"), 0);

function showBusy(message) {
  $("pick").classList.add("hidden");
  $("fail").classList.add("hidden");
  $("busy").classList.remove("hidden");
  $("busy").replaceChildren(loaderBlock({ label: "폴더를 읽고 있어요", description: message }));
}

function showFail(message) {
  $("busy").classList.add("hidden");
  $("pick").classList.add("hidden");
  $("fail").classList.remove("hidden");
  $("fail").replaceChildren(resultBlock({
    figure: "⚠️",
    title: "폴더를 읽지 못했어요",
    description: message,
    buttonEl: button({ label: "다시 선택하기", size: "medium", onClick: () => { $("fail").classList.add("hidden"); $("pick").classList.remove("hidden"); } }),
  }));
}

async function handleRoot(root) {
  try {
    const t0 = performance.now();
    showBusy("파일 목록을 확인하는 중…");
    const scan = await scanFolder(root, (n) => showBusy(`파일 ${n}개를 확인했어요`));
    const diff = await buildDiff(scan, showBusy);
    await removeItem("job");
    await setItem("session", {
      rootName: scan.rootName, fileCount: scan.files.size, readSeconds: Math.round((performance.now() - t0) / 100) / 10,
      repoUrl: diff.repoUrl, headSha: diff.headSha, branch: diff.branch,
      entries: diff.entries, diffText: diff.diffText, warnings: diff.warnings, skippedDirs: diff.skippedDirs,
    });
    location.href = "diff.html";
  } catch (e) {
    showFail(e && e.message ? e.message : String(e));
  }
}

function init() {
  const src = availableSources();
  $("btn-picker").classList.toggle("hidden", !src.picker);
  $("src-note").textContent = src.picker
    ? "폴더 선택 창은 읽기 전용으로 열려요."
    : "이 주소(http)에서는 폴더 끌어다 놓기를 기본으로 쓰고, 안 되면 '폴더 고르기(대체 방식)'를 써 주세요.";

  $("btn-picker").addEventListener("click", async () => {
    try { const root = await fromPicker(); if (root) await handleRoot(root); }
    catch (e) { showFail(e.message || String(e)); }
  });
  $("input-dir").addEventListener("change", async (ev) => {
    const root = fromInput(ev.target.files);
    ev.target.value = "";
    if (root) await handleRoot(root);
  });

  const drop = $("drop");
  ["dragenter", "dragover"].forEach((n) => drop.addEventListener(n, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((n) => drop.addEventListener(n, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => {
    const root = fromDrop(e.dataTransfer); // 반드시 동기 호출
    if (!root) { showFail("파일이 아니라 폴더를 놓아 주세요."); return; }
    handleRoot(root);
  });
  window.addEventListener("dragover", (e) => e.preventDefault()); // 영역 밖에 놓아도 브라우저가 파일을 열지 않게
  window.addEventListener("drop", (e) => e.preventDefault());
}

init();
// 시험용 진입점: 자동화가 폴더 노드 트리를 직접 넣을 수 있게 한다(실제 사용에는 쓰이지 않음)
window.__app = { handleRoot };
