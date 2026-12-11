// HEAD 대비 변경 탐지 + 통합 diff 생성 (브라우저 안에서만 동작, 읽기 전용).
// isomorphic-git 은 변경 "탐지"만 하고 diff 텍스트는 만들지 않으므로 Myers O(ND) 로 직접 만든다.
// 줄바꿈 때문에: Git for Windows 의 core.autocrlf 는 보통 시스템 전역 설정에 있어 브라우저가 읽을 수 없다.
// 그래서 statusMatrix 는 "신규 파일 탐지"에만 쓰고, 수정·삭제는 HEAD blob 과 작업 파일을 직접 비교한다.
import { makeReadOnlyFs } from "./fs_adapter.js";

// ───────────────────────── isomorphic-git 로드 (+ 전역 Buffer 폴리필) ─────────────────────────
let gitPromise = null;

/** isomorphic-git 을 로컬 vendor/ 에서 불러온다. 브라우저 빌드는 전역 Buffer 가 필요하므로 먼저 심는다. */
export function loadGit() {
  if (!gitPromise) {
    gitPromise = (async () => {
      const { Buffer } = await import("./vendor/buffer.esm.js");
      window.Buffer = Buffer;
      await new Promise((resolve, reject) => {
        const s = document.createElement("script");
        s.src = new URL("./vendor/isomorphic-git.umd.min.js", import.meta.url).href;
        s.onload = resolve;
        s.onerror = () => reject(new Error("isomorphic-git 을 불러오지 못했습니다(frontend/vendor/ 확인)."));
        document.head.appendChild(s);
      });
      return window.git;
    })().catch((e) => { gitPromise = null; throw e; });
  }
  return gitPromise;
}

// ───────────────────────── 통합 diff ─────────────────────────
const NOEOL = "\u0001"; // 마지막 줄에 개행이 없음을 나타내는 표식(비교 키에만 쓰고 출력에서 뗀다)

function splitLines(text) {
  if (text === "") return [];
  const lines = text.split("\n");
  if (lines[lines.length - 1] === "") lines.pop();
  else lines[lines.length - 1] += NOEOL;
  return lines;
}

/** Myers O(ND). 변경 수가 maxD 를 넘으면 null(호출부가 통째 교체로 처리). */
export function myersOps(a, b, maxD = 3000) {
  const n = a.length, m = b.length;
  if (n === 0 && m === 0) return [];
  const max = Math.min(n + m, maxD), off = max + 2, v = new Int32Array(2 * max + 5), trace = [];
  for (let d = 0; d <= max; d++) {
    trace.push(v.slice(off - d - 1, off + d + 2));
    for (let k = -d; k <= d; k += 2) {
      let x = (k === -d || (k !== d && v[off + k - 1] < v[off + k + 1])) ? v[off + k + 1] : v[off + k - 1] + 1;
      let y = x - k;
      while (x < n && y < m && a[x] === b[y]) { x++; y++; }
      v[off + k] = x;
      if (x >= n && y >= m) {
        const ops = [];
        let cx = n, cy = m;
        for (let dd = d; dd > 0; dd--) {
          const sn = trace[dd], get = (kk) => sn[kk + dd + 1], ck = cx - cy;
          const pk = (ck === -dd || (ck !== dd && get(ck - 1) < get(ck + 1))) ? ck + 1 : ck - 1;
          const px = get(pk), py = px - pk;
          while (cx > px && cy > py) { ops.push([" ", a[cx - 1]]); cx--; cy--; }
          if (cx === px) ops.push(["+", b[cy - 1]]); else ops.push(["-", a[cx - 1]]);
          cx = px; cy = py;
        }
        while (cx > 0 && cy > 0) { ops.push([" ", a[cx - 1]]); cx--; cy--; }
        return ops.reverse();
      }
    }
  }
  return null;
}

/** 앞뒤 공통 줄을 먼저 떼어 낸 뒤 가운데만 Myers 로 비교한다. 연산: [" "|"-"|"+", 줄]. */
function diffOps(a, b) {
  let s = 0;
  while (s < a.length && s < b.length && a[s] === b[s]) s++;
  let ea = a.length, eb = b.length;
  while (ea > s && eb > s && a[ea - 1] === b[eb - 1]) { ea--; eb--; }
  const ops = [];
  for (let i = 0; i < s; i++) ops.push([" ", a[i]]);
  const A = a.slice(s, ea), B = b.slice(s, eb);
  const mid = myersOps(A, B);
  if (mid) mid.forEach((o) => ops.push(o));
  else { A.forEach((x) => ops.push(["-", x])); B.forEach((x) => ops.push(["+", x])); } // 변경이 너무 많으면 통째로 교체
  for (let i = ea; i < a.length; i++) ops.push([" ", a[i]]);
  return ops;
}

const range = (start, count) => (count === 1 ? String(start) : start + "," + count); // git 표기: 1줄이면 ",1" 생략

/**
 * 한 파일의 통합 diff 를 만든다. status: "modified" | "added" | "deleted".
 * 새 파일엔 `new file mode 100644`, 삭제엔 `deleted file mode 100644` 줄을 넣는다(서버 적용기·git apply 가 필요로 함).
 */
export function unifiedDiff(path, status, aText, bText, ctx = 3) {
  const head = [`diff --git a/${path} b/${path}`];
  if (status === "added") head.push("new file mode 100644");
  if (status === "deleted") head.push("deleted file mode 100644");
  const ops = diffOps(splitLines(aText), splitLines(bText));
  const ch = [];
  ops.forEach(([t], i) => { if (t !== " ") ch.push(i); });
  const added = ops.filter(([t]) => t === "+").length;
  const removed = ops.filter(([t]) => t === "-").length;
  if (!ch.length) {
    // 빈 파일의 추가·삭제는 hunk 가 없다(git 과 같음). 내용이 같은 수정은 호출부에서 걸러진다.
    return { text: status === "modified" ? "" : head.join("\n") + "\n", added, removed };
  }
  head.push(status === "added" ? "--- /dev/null" : `--- a/${path}`);
  head.push(status === "deleted" ? "+++ /dev/null" : `+++ b/${path}`);
  let ap = 0, bp = 0;
  const pos = ops.map(([t]) => { const r = [ap, bp]; if (t !== "+") ap++; if (t !== "-") bp++; return r; });
  const out = head;
  let k = 0;
  while (k < ch.length) {
    let last = ch[k], e = k;
    while (e + 1 < ch.length && ch[e + 1] - last - 1 <= 2 * ctx) { e++; last = ch[e]; } // 사이 공통 줄이 2*ctx 이하면 한 hunk
    const from = Math.max(0, ch[k] - ctx), to = Math.min(ops.length, last + ctx + 1);
    const seg = ops.slice(from, to);
    const aC = seg.filter(([t]) => t !== "+").length, bC = seg.filter(([t]) => t !== "-").length;
    const aS = aC === 0 ? pos[from][0] : pos[from][0] + 1, bS = bC === 0 ? pos[from][1] : pos[from][1] + 1;
    out.push(`@@ -${range(aS, aC)} +${range(bS, bC)} @@`);
    for (const [t, s] of seg) {
      if (s.endsWith(NOEOL)) { out.push(t + s.slice(0, -1)); out.push("\\ No newline at end of file"); }
      else out.push(t + s);
    }
    k = e + 1;
  }
  return { text: out.join("\n") + "\n", added, removed };
}

// ───────────────────────── 파이프라인 ─────────────────────────
const isBinary = (u8) => { const n = Math.min(u8.length, 8000); for (let i = 0; i < n; i++) if (u8[i] === 0) return true; return false; };
const eqBytes = (a, b) => { if (a.length !== b.length) return false; for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false; return true; };
const strictDecoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }); // BOM 보존, 잘못된 UTF-8 은 예외
/** UTF-8 텍스트로 해석한다. 바이너리이거나 UTF-8 이 아니면 null. */
function decodeText(u8) {
  if (isBinary(u8)) return null;
  try { return strictDecoder.decode(u8); } catch { return null; }
}

async function mapPool(items, limit, fn) {
  let next = 0;
  const worker = async () => { while (next < items.length) { const i = next++; await fn(items[i], i); } };
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
}

const SCHEME = /^[a-z][a-z0-9+.-]*:\/\//i;

/** 원격 주소에 서버로 보내면 안 되는 자격 증명(http(s) 의 사용자·토큰, 그 밖의 user:password)이 들어 있는지. */
export function repoUrlHasCredentials(url) {
  const m = (url || "").trim().match(/^([a-z][a-z0-9+.-]*):\/\/([^\/?#]*)@/i);
  if (!m) return false;
  return /^https?$/i.test(m[1]) || m[2].includes(":");
}

/**
 * 원격 주소를 https 형태로 정리한다(.git 접미사 제거, scp 식·ssh·git 주소 변환). 못 읽으면 "".
 * 주소 안의 사용자 이름·비밀번호·토큰(`https://user:token@host/...`)은 지운다: 서버·화면·복사본으로 나가지 않게 한다.
 * ssh·git 주소의 포트는 https 와 무관하므로 버린다.
 */
export function normalizeRepoUrl(url) {
  if (!url) return "";
  let u = url.trim();
  if (!SCHEME.test(u)) {
    // scp 식 `[user@]host:org/repo`(콜론 앞에 슬래시가 없고, 한 글자 호스트는 Windows 드라이브라 제외)
    const scp = u.match(/^(?:[^@\/\\]+@)?([^@\/\\:]{2,}):(?!\/\/)(.+)$/);
    if (!scp) return u.replace(/[\/\\]+$/, "").replace(/\.git$/, ""); // 로컬 경로 원격은 그대로 둔다
    u = `https://${scp[1]}/${scp[2].replace(/^\/+/, "")}`;
  }
  try {
    const p = new URL(u);
    const ssh = /^(ssh|git|git\+ssh|ssh\+git):$/i.test(p.protocol);
    const scheme = /^http:$/i.test(p.protocol) ? "http" : "https";
    const port = !ssh && p.port ? `:${p.port}` : "";
    u = `${scheme}://${p.hostname}${port}${p.pathname}`;
  } catch {
    u = u.replace(/^([a-z][a-z0-9+.-]*:\/\/)[^\/?#]*@/i, "$1"); // 해석하지 못해도 자격 증명 부분은 지운다
  }
  return u.replace(/\/+$/, "").replace(/\.git$/, "");
}

/**
 * 읽어 둔 폴더에서 HEAD 대비 변경을 찾아 diff 를 만든다.
 * @param {{files:Map, skipped:string[]}} scan folder_source.scanFolder 의 결과
 * @param {(msg:string)=>void} onProgress 진행 안내
 * @returns {Promise<{headSha, branch, authorMail, authorName, repoUrl, entries, diffText, warnings, timingsMs, fsReads, fsWriteAttempts}>}
 */
export async function buildDiff(scan, onProgress = () => {}) {
  const git = await loadGit();
  const { files, skipped } = scan;
  const counters = { reads: 0, writeAttempts: [] };
  const fs = makeReadOnlyFs(files, counters);
  const dir = "/";
  const R = { entries: [], warnings: [], timingsMs: {} };
  const lap = () => { const t = performance.now(); return () => Math.round(performance.now() - t); };

  if (!files.has(".git/HEAD")) {
    throw new Error("열어 주신 폴더에서 git 기록(.git 폴더)을 찾지 못했어요. git 으로 관리하는 프로젝트의 가장 바깥 폴더를 열어 주세요.");
  }
  let t = lap();
  try { R.headSha = await git.resolveRef({ fs, dir, ref: "HEAD" }); }
  catch { throw new Error("마지막 커밋을 읽지 못했어요. 아직 커밋을 한 번도 하지 않은 프로젝트이거나 git 기록이 손상된 것 같아요."); }
  R.branch = await git.currentBranch({ fs, dir }).catch(() => null) || ""; // 분리된 HEAD 면 빈 값
  // 접속 로그용 자기 신고 값: 폴더 자신의 .git/config 의 user 항목만 읽는다(시스템·전역 설정은 브라우저가 못 읽는다)
  const cfg = async (path) => { try { return (await git.getConfig({ fs, dir, path })) || ""; } catch { return ""; } };
  R.authorMail = await cfg("user.email");
  R.authorName = await cfg("user.name");
  let rawUrl = "";
  try { rawUrl = (await git.getConfig({ fs, dir, path: "remote.origin.url" })) || ""; } catch { /* 원격이 없을 수 있다 */ }
  R.repoUrl = normalizeRepoUrl(rawUrl);
  if (repoUrlHasCredentials(rawUrl)) R.warnings.push("origin 원격 주소에 들어 있던 사용자 이름·토큰은 빼고 보냅니다. 폴더의 .git/config 에 토큰이 평문으로 저장돼 있으니 git 자격 증명 관리자 사용을 검토해 주세요.");
  if (!R.repoUrl) R.warnings.push("origin 원격 주소를 찾지 못했습니다. 서버가 로컬 경로로 읽도록 설정돼 있어야 합니다.");
  R.timingsMs.refs = t();

  // (1) HEAD 에 있는 파일: blob 과 작업 파일을 직접 비교
  t = lap();
  onProgress("HEAD 와 비교하는 중…");
  const tracked = await git.listFiles({ fs, dir, ref: "HEAD" });
  const trackedSet = new Set(tracked);
  const skippedTracked = [];
  const perFile = []; // {path, entry, diff}
  const underSkipped = (p) => skipped.some((d) => p === d || p.startsWith(d + "/"));
  const submodules = []; // HEAD 트리의 gitlink(서브모듈): 이 저장소에 내용이 없어 비교할 수 없다
  const unreadable = []; // blob 이 로컬에 없는 파일(partial clone·alternates 등): 그 파일만 빼고 계속한다
  const isFolder = (p) => { for (const k of files.keys()) if (k.startsWith(p + "/")) return true; return false; };

  await mapPool(tracked, 8, async (p) => {
    try { await compareTracked(p); } catch {
      if (!files.has(p) && isFolder(p)) submodules.push(p);
      else unreadable.push(p);
    }
  });
  async function compareTracked(p) {
    const f = files.get(p);
    if (!f) {
      if (underSkipped(p)) { skippedTracked.push(p); return; }
      const { blob } = await git.readBlob({ fs, dir, oid: R.headSha, filepath: p });
      const a = decodeText(blob);
      if (a === null) {
        perFile.push({ path: p, entry: { path: p, status: "deleted", binary: true, added: 0, removed: 0 }, diff: `diff --git a/${p} b/${p}\ndeleted file mode 100644\nBinary files a/${p} and /dev/null differ\n` });
        return;
      }
      const d = unifiedDiff(p, "deleted", a, "");
      perFile.push({ path: p, entry: { path: p, status: "deleted", binary: false, added: 0, removed: d.removed }, diff: d.text });
      return;
    }
    const wBytes = await f.read();
    const { blob } = await git.readBlob({ fs, dir, oid: R.headSha, filepath: p });
    if (eqBytes(blob, wBytes)) return;
    const a = decodeText(blob), bRaw = decodeText(wBytes);
    if (a === null || bRaw === null) {
      perFile.push({ path: p, entry: { path: p, status: "modified", binary: true, added: 0, removed: 0 }, diff: `diff --git a/${p} b/${p}\nBinary files a/${p} and b/${p} differ\n` });
      return;
    }
    // HEAD 가 LF 인데 작업 파일만 CRLF 면(autocrlf 환경) 줄바꿈 변환일 뿐이므로 LF 로 맞춰 비교한다.
    const b = a.includes("\r\n") ? bRaw : bRaw.replace(/\r\n/g, "\n");
    if (a === b) { R.crlfOnly = (R.crlfOnly || 0) + 1; return; }
    const d = unifiedDiff(p, "modified", a, b);
    perFile.push({ path: p, entry: { path: p, status: "modified", binary: false, added: d.added, removed: d.removed }, diff: d.text });
  }
  R.timingsMs.compare = t();

  // (2) 신규 파일: HEAD 에 없는 후보만 statusMatrix 로 묻는다(.gitignore 는 isomorphic-git 이 적용)
  t = lap();
  const inSubmodule = (p) => submodules.some((s) => p.startsWith(s + "/"));
  const candidates = [...files.keys()].filter((p) => !trackedSet.has(p) && !p.startsWith(".git/") && !inSubmodule(p));
  let newFiles = [];
  if (candidates.length) {
    const matrix = await git.statusMatrix({ fs, dir, filepaths: candidates });
    newFiles = matrix.filter(([, h, w]) => h === 0 && w === 2).map((r) => r[0]);
  }
  R.timingsMs.newFiles = t();
  await mapPool(newFiles, 8, async (p) => {
    const bytes = await files.get(p).read();
    const raw = decodeText(bytes);
    if (raw === null) {
      perFile.push({ path: p, entry: { path: p, status: "added", binary: true, added: 0, removed: 0 }, diff: `diff --git a/${p} b/${p}\nnew file mode 100644\nBinary files /dev/null and b/${p} differ\n` });
      return;
    }
    const d = unifiedDiff(p, "added", "", raw.replace(/\r\n/g, "\n"));
    perFile.push({ path: p, entry: { path: p, status: "added", binary: false, added: d.added, removed: 0 }, diff: d.text });
  });

  perFile.sort((x, y) => (x.path < y.path ? -1 : x.path > y.path ? 1 : 0));
  R.entries = perFile.map((x) => x.entry);
  R.diffText = perFile.map((x) => x.diff).join("");
  R.skippedDirs = skipped;
  R.skippedTracked = skippedTracked.sort();
  if (skippedTracked.length) {
    R.warnings.push(`건너뛴 폴더(.gitignore 기준) 안에 추적되는 파일이 ${skippedTracked.length}개 있어 삭제로 보지 않고 제외했습니다: ${skippedTracked.slice(0, 5).join(", ")}${skippedTracked.length > 5 ? " 외" : ""}. 이 파일들의 변경은 diff 에 없습니다.`);
  }
  const list = (xs) => xs.sort().slice(0, 5).join(", ") + (xs.length > 5 ? " 외" : "");
  if (submodules.length) R.warnings.push(`서브모듈 ${submodules.length}개(${list(submodules)})는 이 저장소에 내용이 없어 비교하지 않았습니다. 서브모듈 안의 변경은 diff 에 없습니다.`);
  if (unreadable.length) R.warnings.push(`HEAD 의 내용을 읽지 못한 파일 ${unreadable.length}개(${list(unreadable)})는 비교에서 뺐습니다. 부분 클론(--filter)·공유 객체 저장소라 로컬에 내용이 없을 수 있습니다.`);
  if (R.crlfOnly) R.warnings.push(`줄바꿈(CRLF↔LF)만 다른 파일 ${R.crlfOnly}개는 변경으로 보지 않고 제외했습니다.`);
  if (R.entries.some((e) => e.binary)) R.warnings.push("바이너리 파일의 변경은 diff 에 내용이 없어 서버 작업공간에 반영되지 않습니다(변경 사실만 전달).");
  R.fsReads = counters.reads;
  R.fsWriteAttempts = counters.writeAttempts.length;
  return R;
}
