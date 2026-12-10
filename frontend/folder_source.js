// 폴더 소스: 브라우저가 사용자 폴더를 읽는 세 가지 방법을 같은 모양(노드 트리)으로 감싼다.
//   ① showDirectoryPicker({mode:"read"})  — 보안 컨텍스트(localhost/https)에서만 가능
//   ② 폴더 끌어다 놓기(webkitGetAsEntry)   — 사내 http 에서의 기본
//   ③ <input type="file" webkitdirectory>  — 예비(전체 목록을 한꺼번에 받으므로 건너뛰기 불가)
// 노드: { name, kind: "file"|"dir", getFile(): Promise<File>, children(): Promise<Node[]> }
// scanFolder 가 노드 트리를 훑어 .gitignore 기준으로 무거운 폴더를 건너뛰고 {files, skipped} 를 돌려준다.

// ───────────────────────── 소스 ①②③ → 노드 ─────────────────────────

/** 이 환경에서 쓸 수 있는 폴더 소스 정보. */
export function availableSources() {
  return {
    picker: typeof window.showDirectoryPicker === "function" && window.isSecureContext,
    drop: true,
    input: true,
    secure: window.isSecureContext,
  };
}

/** ① 폴더 선택 창을 열어 읽기 전용으로 폴더를 받는다. 사용자가 취소하면 null. */
export async function fromPicker() {
  let handle;
  try {
    handle = await window.showDirectoryPicker({ mode: "read" });
  } catch (e) {
    if (e && e.name === "AbortError") return null;
    throw e;
  }
  const root = nodeFromHandle(handle);
  root.handle = handle; // 같은 폴더를 다시 읽을 수 있게 호출한 쪽이 저장한다
  return root;
}

/** 저장해 둔 폴더 핸들에서 노드 트리를 다시 만든다("폴더 다시 읽기"). */
export function fromHandle(handle) {
  const root = nodeFromHandle(handle);
  root.handle = handle;
  return root;
}

function nodeFromHandle(h) {
  if (h.kind === "file") return { name: h.name, kind: "file", getFile: () => h.getFile() };
  return {
    name: h.name,
    kind: "dir",
    async children() {
      const out = [];
      for await (const child of h.values()) out.push(nodeFromHandle(child));
      return out;
    },
  };
}

/**
 * ② drop 이벤트의 DataTransfer 에서 폴더를 받는다. 반드시 이벤트 핸들러 안에서 동기적으로 호출해야 한다
 * (await 뒤에는 webkitGetAsEntry 가 null 을 돌려준다). 폴더가 아니면 null.
 */
export function fromDrop(dataTransfer) {
  const entries = Array.from(dataTransfer.items || [])
    .map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null))
    .filter(Boolean);
  const root = entries[0];
  if (!root || !root.isDirectory) return null;
  return nodeFromEntry(root);
}

function readAllEntries(reader) {
  return new Promise((resolve, reject) => {
    const all = [];
    (function next() {
      reader.readEntries((es) => {
        if (!es.length) return resolve(all);
        all.push(...es);
        next();
      }, reject);
    })();
  });
}

/** FileSystemEntry → 노드. (테스트 환경에서는 같은 모양의 흉내 객체를 넣을 수 있다) */
export function nodeFromEntry(entry) {
  if (entry.isFile) {
    return { name: entry.name, kind: "file", getFile: () => new Promise((res, rej) => entry.file(res, rej)) };
  }
  return {
    name: entry.name,
    kind: "dir",
    async children() {
      return (await readAllEntries(entry.createReader())).map(nodeFromEntry);
    },
  };
}

/** ③ <input webkitdirectory> 의 FileList 에서 폴더를 받는다. 비어 있으면 null. */
export function fromInput(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return null;
  const rootName = (files[0].webkitRelativePath || "").split("/")[0] || "폴더";
  const root = { name: rootName, kind: "dir", _kids: new Map() };
  for (const f of files) {
    const parts = (f.webkitRelativePath || f.name).split("/").slice(1); // 첫 조각은 폴더 이름
    let cur = root;
    parts.forEach((part, i) => {
      if (i === parts.length - 1) {
        cur._kids.set(part, { name: part, kind: "file", getFile: async () => f });
      } else {
        if (!cur._kids.has(part)) cur._kids.set(part, { name: part, kind: "dir", _kids: new Map() });
        cur = cur._kids.get(part);
      }
    });
  }
  const finish = (n) => {
    if (n.kind === "dir") {
      const kids = [...n._kids.values()];
      n.children = async () => kids;
      kids.forEach(finish);
    }
  };
  finish(root);
  return root;
}

// ───────────────────────── .gitignore 해석 ─────────────────────────
// git 규칙의 실용적인 부분 집합: 주석·빈 줄, `!` 부정, 끝의 `/`(폴더 전용), 앞의 `/`(고정), 가운데 `/`(고정),
// `*`·`?`·`[...]`·`**`, 폴더별 .gitignore(깊은 쪽이 우선), `.git/info/exclude`. 마지막으로 일치한 규칙이 이긴다.

function globToRegex(glob, anchored) {
  let re = "";
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === "*") {
      if (glob[i + 1] === "*") {
        const prevSlash = i === 0 || glob[i - 1] === "/";
        if (prevSlash && glob[i + 2] === "/") { re += "(?:.*/)?"; i += 2; }
        else if (prevSlash && i + 2 === glob.length) { re += ".*"; i += 1; }
        else { re += "[^/]*"; i += 1; }
      } else re += "[^/]*";
    } else if (c === "?") re += "[^/]";
    else if (c === "[") {
      const j = glob.indexOf("]", i + 2);
      if (j === -1) re += "\\[";
      else {
        let cls = glob.slice(i + 1, j);
        if (cls[0] === "!") cls = "^" + cls.slice(1);
        re += "[" + cls.replace(/\\/g, "\\\\") + "]";
        i = j;
      }
    } else if (c === "\\" && i + 1 < glob.length) { re += glob[++i].replace(/[.*+?^${}()|[\]\\/]/g, "\\$&"); }
    else re += c.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
  }
  return new RegExp("^" + (anchored ? "" : "(?:.*/)?") + re + "$");
}

function parseIgnoreLine(raw) {
  let line = raw.replace(/\r$/, "");
  if (!line || line[0] === "#") return null;
  line = line.replace(/(?<!\\)[ \t]+$/, "");
  if (!line) return null;
  let negate = false;
  if (line[0] === "!") { negate = true; line = line.slice(1); }
  else if (line.startsWith("\\!") || line.startsWith("\\#")) line = line.slice(1);
  let dirOnly = false;
  if (line.endsWith("/")) { dirOnly = true; line = line.slice(0, -1); }
  if (!line) return null;
  const anchored = line.includes("/");
  if (line[0] === "/") line = line.slice(1);
  return { negate, dirOnly, re: globToRegex(line, anchored) };
}

/** .gitignore 규칙 모음. addFile(폴더 경로, 파일 내용)으로 규칙을 더하고 isIgnored(경로, 폴더 여부)로 묻는다. */
export function createIgnore() {
  const byDir = new Map(); // 폴더 경로("" = 루트) → 규칙 배열
  return {
    addFile(dir, text) {
      const rules = text.split("\n").map(parseIgnoreLine).filter(Boolean);
      if (rules.length) byDir.set(dir, (byDir.get(dir) || []).concat(rules));
    },
    isIgnored(path, isDir) {
      const parts = path.split("/");
      let ignored = false;
      // 얕은 폴더의 규칙부터 적용하고, 깊은 폴더의 규칙이 나중에 덮어쓴다
      for (let depth = 0; depth < parts.length; depth++) {
        const dir = parts.slice(0, depth).join("/");
        const rules = byDir.get(dir);
        if (!rules) continue;
        const rel = parts.slice(depth).join("/");
        for (const r of rules) {
          if (r.dirOnly && !isDir) continue;
          if (r.re.test(rel)) ignored = !r.negate;
        }
      }
      return ignored;
    },
  };
}

// ───────────────────────── 폴더 훑기 ─────────────────────────

async function readText(node) {
  const f = await node.getFile();
  return new TextDecoder("utf-8").decode(await f.arrayBuffer());
}

/** 파일 노드 → 지연 읽기 핸들. 내용은 처음 필요할 때만 읽고 한 번 읽은 것은 보관한다. */
function lazyFile(node) {
  let filePromise = null;
  let bufPromise = null;
  const file = () => (filePromise ||= node.getFile());
  return {
    async stat() { const f = await file(); return { size: f.size, mtimeMs: f.lastModified }; },
    read() { return (bufPromise ||= file().then((f) => f.arrayBuffer()).then((b) => new Uint8Array(b))); },
  };
}

async function readExclude(rootKids) {
  const git = rootKids.find((k) => k.kind === "dir" && k.name === ".git");
  if (!git) return "";
  const info = (await git.children()).find((k) => k.kind === "dir" && k.name === "info");
  if (!info) return "";
  const ex = (await info.children()).find((k) => k.kind === "file" && k.name === "exclude");
  return ex ? readText(ex) : "";
}

/**
 * 노드 트리를 훑는다. 루트의 .git 은 통째로 읽고, 나머지는 .gitignore 에 걸리는 폴더를 건너뛴다.
 * 중첩된 .git(내장 저장소)도 건너뛴다.
 * @returns {{rootName:string, files:Map, skipped:string[]}} skipped 는 건너뛴 폴더 경로
 */
export async function scanFolder(root, onProgress = () => {}) {
  const files = new Map();
  const skipped = [];
  const ignore = createIgnore();
  const rootKids = await root.children();
  ignore.addFile("", await readExclude(rootKids));

  async function walk(kids, relDir) {
    const gi = kids.find((k) => k.kind === "file" && k.name === ".gitignore");
    if (gi) ignore.addFile(relDir, await readText(gi));
    for (const kid of kids) {
      const path = relDir ? relDir + "/" + kid.name : kid.name;
      if (kid.kind === "file") {
        files.set(path, lazyFile(kid));
        if (files.size % 200 === 0) onProgress(files.size);
        continue;
      }
      if (kid.name === ".git") {
        if (relDir === "") await walkAll(await kid.children(), path); // 루트 .git 은 전부 읽는다
        else skipped.push(path);                                       // 중첩 .git 은 건너뜀
        continue;
      }
      if (ignore.isIgnored(path, true)) { skipped.push(path); continue; }
      await walk(await kid.children(), path);
    }
  }
  async function walkAll(kids, relDir) {
    for (const kid of kids) {
      const path = relDir + "/" + kid.name;
      if (kid.kind === "file") files.set(path, lazyFile(kid));
      else await walkAll(await kid.children(), path);
    }
  }

  await walk(rootKids, "");
  onProgress(files.size);
  return { rootName: root.name, files, skipped };
}
