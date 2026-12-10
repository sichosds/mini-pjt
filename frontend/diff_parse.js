// 통합 diff 텍스트(우리가 만든 `diff --git` 형식)를 파일별로 나누고, 줄 번호가 붙은 hunk 로 읽는다.
// 리뷰의 근거 인용(`경로:줄`)을 펼쳐 보여 주거나, 리뷰에 보낼 파일만 골라 diff 를 다시 조립할 때 쓴다.

/** diff 전체를 파일 단위 조각 [{path, text}] 로 나눈다. `diff --git a/x b/x` 줄에서 새 조각이 시작된다. */
export function splitDiffByFile(diffText) {
  const out = [];
  let cur = null;
  for (const line of String(diffText || "").split(/(?<=\n)/)) {
    const m = line.match(/^diff --git a\/(.+?) b\/(.+?)\r?\n?$/);
    if (m) { cur = { path: m[2], text: "" }; out.push(cur); }
    if (cur) cur.text += line;
  }
  return out;
}

/** 고른 경로의 조각만 이어 붙인 diff. paths 가 없으면 전체를 그대로 돌려준다. */
export function selectDiff(diffText, paths) {
  if (!paths) return diffText || "";
  const want = new Set(paths);
  return splitDiffByFile(diffText).filter((f) => want.has(f.path)).map((f) => f.text).join("");
}

/** 한 파일 조각을 hunk 목록으로 읽는다. 각 줄: {k: "+"|"-"|" ", text, oldNo, newNo}. 바이너리면 binary: true. */
export function parseFile(text) {
  const hunks = [];
  let h = null, o = 0, n = 0;
  const binary = /^Binary files /m.test(text);
  for (const line of String(text).split("\n")) {
    const m = line.match(/^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/);
    if (m) {
      o = +m[1]; n = +m[3];
      h = { header: line, newStart: n, newEnd: n + (m[4] == null ? 1 : +m[4]) - 1, lines: [] };
      hunks.push(h);
      continue;
    }
    if (!h) continue;
    const c = line[0];
    if (c === "+") h.lines.push({ k: "+", text: line.slice(1), oldNo: null, newNo: n++ });
    else if (c === "-") h.lines.push({ k: "-", text: line.slice(1), oldNo: o++, newNo: null });
    else if (c === " ") h.lines.push({ k: " ", text: line.slice(1), oldNo: o++, newNo: n++ });
  }
  return { hunks, binary };
}

/** diff 전체를 Map(경로 → {text, hunks, binary}) 로 만든다. */
export function indexDiff(diffText) {
  const map = new Map();
  for (const f of splitDiffByFile(diffText)) map.set(f.path, { text: f.text, ...parseFile(f.text) });
  return map;
}
