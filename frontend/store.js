// 단계(페이지) 사이에서 상태를 넘기는 저장소. 페이지가 서로 다른 HTML 이라 메모리를 공유할 수 없고,
// diff 가 수 MB 가 될 수 있어 sessionStorage(약 5MB) 대신 IndexedDB 를 쓴다. 탭을 닫으면 지워지도록 sessionStorage 에 탭 id 만 둔다.
//   session: 폴더에서 만든 결과 {rootName, repoUrl, headSha, branch, entries, diffText, warnings, skippedDirs, fileCount}
//   job:     리뷰 요청 상태 {status: "queued"|"running"|"done"|"error"|"cancelled", answer, contexts, trace, error, startedAt, elapsedMs}

const DB = "mini-review";
const STORE = "kv";

function tabKey() {
  let id = sessionStorage.getItem("tabKey");
  if (!id) { id = Math.random().toString(36).slice(2); sessionStorage.setItem("tabKey", id); }
  return id;
}

function open() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function tx(mode, fn) {
  const db = await open();
  return new Promise((resolve, reject) => {
    const t = db.transaction(STORE, mode);
    const r = fn(t.objectStore(STORE));
    t.oncomplete = () => { db.close(); resolve(r && r.result); };
    t.onerror = () => { db.close(); reject(t.error); };
  });
}

const key = (name) => tabKey() + ":" + name;
export const getItem = (name) => tx("readonly", (s) => s.get(key(name)));
export const setItem = (name, value) => tx("readwrite", (s) => s.put(value, key(name)));
export const removeItem = (name) => tx("readwrite", (s) => s.delete(key(name)));

/** 세션이 없으면 첫 단계로 돌려보낸다. */
export async function requireSession() {
  const s = await getItem("session");
  if (!s) { location.replace("index.html"); return null; }
  return s;
}

/** 후속 질문에 쓰는 리뷰 ID(리뷰 요청 때 보낸 X-Request-Id). 새로고침해도 남도록 sessionStorage 에 둔다. */
const REVIEW_ID_KEY = "review_id";
export function getReviewId() { try { return sessionStorage.getItem(REVIEW_ID_KEY) || ""; } catch { return ""; } }
export function setReviewId(id) { try { sessionStorage.setItem(REVIEW_ID_KEY, id); } catch { /* 저장 불가면 후속 질문만 쓸 수 없다 */ } }
export function clearReviewId() { try { sessionStorage.removeItem(REVIEW_ID_KEY); } catch { /* 무시 */ } }
