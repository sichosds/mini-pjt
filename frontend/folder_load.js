// 폴더를 읽어 HEAD 대비 diff 를 만들고 이 탭에 저장한다. 첫 화면(폴더 열기)과 "폴더 다시 읽기"가 함께 쓴다.
import { scanFolder, fromHandle } from "./folder_source.js";
import { buildDiff } from "./git_diff.js";
import { getItem, setItem, removeItem } from "./store.js";

/** 폴더 노드 하나를 읽어 세션으로 저장하고 돌려준다. onProgress(문구)로 진행을 알린다. */
export async function loadFolder(root, onProgress = () => {}) {
  const t0 = performance.now();
  onProgress("파일 목록을 확인하는 중…");
  const scan = await scanFolder(root, (n) => onProgress(`파일 ${n}개를 확인했어요`));
  const diff = await buildDiff(scan, onProgress);
  await removeItem("job");
  const session = {
    rootName: scan.rootName, fileCount: scan.files.size, readSeconds: Math.round((performance.now() - t0) / 100) / 10,
    repoUrl: diff.repoUrl, headSha: diff.headSha, branch: diff.branch, authorMail: diff.authorMail, authorName: diff.authorName,
    entries: diff.entries, diffText: diff.diffText, warnings: diff.warnings, skippedDirs: diff.skippedDirs,
  };
  await setItem("session", session);
  // 폴더 선택 창으로 연 경우에만 핸들이 있어 다시 읽을 수 있다(끌어다 놓기·파일 선택은 브라우저가 핸들을 주지 않는다)
  try { if (root.handle) await setItem("folder", root.handle); else await removeItem("folder"); } catch { await removeItem("folder").catch(() => {}); }
  return session;
}

/** 다시 읽을 수 있는 폴더가 저장돼 있는지. */
export async function hasRereadableFolder() {
  try { return !!(await getItem("folder")); } catch { return false; }
}

/** 저장해 둔 폴더를 다시 읽는다. 읽기 권한이 풀렸으면 다시 묻는다(클릭 같은 사용자 동작 안에서 불러야 한다). */
export async function rereadFolder(onProgress = () => {}) {
  const handle = await getItem("folder");
  if (!handle) throw new Error("다시 읽을 폴더가 없어요. 폴더를 다시 선택해 주세요.");
  let perm = await handle.queryPermission({ mode: "read" });
  if (perm !== "granted") perm = await handle.requestPermission({ mode: "read" });
  if (perm !== "granted") throw new Error("폴더를 읽을 권한이 없어요. 읽기 권한을 허용해 주세요.");
  return loadFolder(fromHandle(handle), onProgress);
}
