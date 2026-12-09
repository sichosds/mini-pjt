// 읽기 전용 fs 어댑터: isomorphic-git 이 요구하는 fs.promises 모양을 브라우저가 읽은 파일 목록 위에 만든다.
// 쓰기류(writeFile·unlink·mkdir·rmdir·symlink)는 아무것도 하지 않고 시도 횟수만 센다(사용자 폴더는 절대 바뀌지 않는다).
// files: Map<경로(앞 슬래시 없음), {read(): Promise<Uint8Array>, stat(): Promise<{size, mtimeMs}>}>

/** 경로를 정규화한다. 역슬래시·빈 조각·`.` 을 없애 `/`·`.`·`""` 가 모두 루트가 되게 한다. */
export function normPath(p) {
  return String(p).replace(/\\/g, "/").split("/").filter((seg) => seg !== "" && seg !== ".").join("/");
}

function enoent(p) {
  const e = new Error("ENOENT: no such file or directory, '" + p + "'");
  e.code = "ENOENT";
  return e;
}

function makeStat(type, size, mtimeMs) {
  return {
    type,
    mode: type === "dir" ? 0o40000 : 0o100644,
    size, ino: 0, dev: 0, uid: 1, gid: 1,
    mtimeMs, ctimeMs: mtimeMs,
    isFile: () => type === "file",
    isDirectory: () => type === "dir",
    isSymbolicLink: () => false,
  };
}

/** 폴더 구조(디렉터리 → 자식 이름 집합)를 파일 경로 목록에서 만든다. */
function buildDirs(files) {
  const dirs = new Map([["", new Set()]]);
  for (const p of files.keys()) {
    const parts = p.split("/");
    let cur = "";
    for (let i = 0; i < parts.length; i++) {
      const parent = cur;
      cur = cur ? cur + "/" + parts[i] : parts[i];
      if (!dirs.has(parent)) dirs.set(parent, new Set());
      dirs.get(parent).add(parts[i]);
      if (i < parts.length - 1 && !dirs.has(cur)) dirs.set(cur, new Set());
    }
  }
  return dirs;
}

/**
 * 읽기 전용 fs 를 만든다.
 * @param {Map} files 경로 → 파일 핸들(read, stat)
 * @param {{reads:number, writeAttempts:string[]}} counters 읽기 횟수·쓰기 시도 기록(시험·검증용)
 */
export function makeReadOnlyFs(files, counters = { reads: 0, writeAttempts: [] }) {
  const dirs = buildDirs(files);
  const noopWrite = (name) => async () => { counters.writeAttempts.push(name); };
  const statOf = async (p) => {
    const n = normPath(p);
    if (dirs.has(n)) return makeStat("dir", 0, 0);
    const f = files.get(n);
    if (!f) throw enoent(p);
    const s = await f.stat();
    return makeStat("file", s.size, s.mtimeMs);
  };
  return {
    promises: {
      async readFile(p, opts) {
        counters.reads++;
        const f = files.get(normPath(p));
        if (!f) throw enoent(p);
        const buf = await f.read();
        const enc = typeof opts === "string" ? opts : opts && opts.encoding;
        return enc ? new TextDecoder("utf-8").decode(buf) : buf;
      },
      async readdir(p) {
        const d = dirs.get(normPath(p));
        if (!d) throw enoent(p);
        return [...d];
      },
      stat: statOf,
      lstat: statOf,
      async readlink(p) { throw enoent(p); },
      writeFile: noopWrite("writeFile"),
      unlink: noopWrite("unlink"),
      mkdir: noopWrite("mkdir"),
      rmdir: noopWrite("rmdir"),
      symlink: noopWrite("symlink"),
    },
  };
}
