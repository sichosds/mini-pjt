// 1단계(폴더 선택): 폴더를 읽어 HEAD 대비 diff 를 만들고 저장한 뒤 diff.html 로 넘어간다.
import { availableSources, fromPicker, fromDrop, fromInput } from "./folder_source.js";
import { loadFolder } from "./folder_load.js";
import { mountServerStatus } from "./server_status.js";
import { renderStepper, loaderBlock, resultBlock, button } from "./ui.js";

const $ = (id) => document.getElementById(id);
renderStepper($("stepper"), 0);

function showBusy(message) {
  $("pick").classList.add("hidden");
  $("fail").classList.add("hidden");
  $("busy").classList.remove("hidden");
  $("busy").replaceChildren(loaderBlock({ label: "폴더를 읽고 있어요", description: message }));
}

/** 처음 화면(폴더 선택)으로 되돌린다. */
function showPick() {
  $("busy").classList.add("hidden");
  $("fail").classList.add("hidden");
  $("pick").classList.remove("hidden");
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
    showBusy("파일 목록을 확인하는 중…");
    await loadFolder(root, showBusy);
    location.href = "diff.html";
  } catch (e) {
    showFail(e && e.message ? e.message : String(e));
  }
}

function init() {
  const src = availableSources();
  // 같은 일을 하는 버튼은 하나만 보인다: 이 브라우저가 지원하면 폴더 선택 창, 아니면 파일 선택 창(webkitdirectory)
  $("btn-picker").classList.toggle("hidden", !src.picker);
  $("lbl-input").classList.toggle("hidden", src.picker);
  $("src-note").textContent = src.picker
    ? "읽기 권한을 묻는 창이 뜨면 '보기'를 허용해 주세요."
    : "브라우저가 업로드를 물어도 괜찮아요. 파일은 올라가지 않아요.";
  const openChooser = () => (src.picker ? $("btn-picker").click() : $("input-dir").click());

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
  drop.addEventListener("click", openChooser);
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openChooser(); } });
  ["dragenter", "dragover"].forEach((n) => drop.addEventListener(n, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((n) => drop.addEventListener(n, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => {
    const root = fromDrop(e.dataTransfer); // 반드시 동기 호출
    if (!root) { showFail("파일이 아니라 프로젝트 폴더를 끌어다 놓아 주세요."); return; }
    handleRoot(root);
  });
  window.addEventListener("dragover", (e) => e.preventDefault()); // 영역 밖에 놓아도 브라우저가 파일을 열지 않게
  window.addEventListener("drop", (e) => e.preventDefault());
}

init();
mountServerStatus($("server-status"));
// 변경 확인 화면에서 브라우저 뒤로 가기로 돌아오면 브라우저가 "읽는 중" 화면 그대로(bfcache) 되살린다 → 처음 화면으로 되돌린다
window.addEventListener("pageshow", (e) => { if (e.persisted) showPick(); });
// 시험용 진입점: 자동화가 폴더 노드 트리를 직접 넣을 수 있게 한다(실제 사용에는 쓰이지 않음)
window.__app = { handleRoot };
