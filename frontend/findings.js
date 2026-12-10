// 리뷰 발견 사항 한 건을 다루는 순수 함수 모음: 식별 키, 근거 인용(`경로:줄`) 추출, 변경 파일과 짝짓기,
// 그리고 "고쳤어요" 표시(이 탭의 sessionStorage 에만 저장). 화면 코드와 다른 모듈이 함께 쓴다.

/** 문자열 → 짧은 해시(36진수). 항목을 가리키는 키를 만드는 데 쓴다. */
export function hash(s) {
  let h = 5381;
  for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0;
  return (h >>> 0).toString(36);
}

/** 항목 첫 줄에서 제목만 뽑는다(끝의 `관점 · 유형` 태그와 굵게 표시 제거). */
export function findingTitle(raw) {
  const first = String(raw).split("\n")[0];
  return first.replace(/\s*`[^`·]+[·ㆍ・][^`]+`\s*$/, "").replace(/\*\*|`/g, "").replace(/\s+/g, " ").trim();
}

/** 같은 지적이 다시 나와도 같은 키가 되도록 제목만으로 만든 키. */
export function findingKey(raw) {
  return hash(findingTitle(raw).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ""));
}

const EXT = "py|js|jsx|ts|tsx|mjs|java|kt|go|rb|rs|php|cs|cpp|c|h|sql|yaml|yml|json|toml|ini|cfg|conf|env|md|txt|html|css|scss|sh|bat|xml|properties|gradle|lock";
const REF_RE = new RegExp(String.raw`(?<![\w./-])((?:[\w.@-]+/)*[\w@-][\w.@-]*\.(?:${EXT}))(?::(\d+)(?:\s*[-–~]\s*(\d+))?)?(?![\w])`, "gi");

/** 글 안의 근거 인용을 [{path, line, end}] 로 뽑는다. `a/b.py:12-18` · `b.py:12` · `b.py` 를 모두 알아본다. */
export function extractRefs(text) {
  const out = [];
  for (const m of String(text).matchAll(REF_RE)) {
    out.push({ path: m[1], line: m[2] ? +m[2] : 0, end: m[3] ? +m[3] : m[2] ? +m[2] : 0 });
  }
  return out;
}

/** 한 토막(백틱 안 글자 전체)이 근거 인용이면 {path, line, end}, 아니면 null. */
export function parseRefToken(text) {
  const t = String(text).trim();
  const refs = extractRefs(t);
  if (refs.length !== 1) return null;
  const r = refs[0];
  const whole = r.path + (r.line ? ":" + r.line + (r.end && r.end !== r.line ? "-" + r.end : "") : "");
  return t.replace(/\s+/g, "") === whole.replace(/\s+/g, "") ? r : null;
}

/** 규칙·문서 ID(CR-PY-005, FD-LR-004 …) 모양인지. */
export const isDocId = (t) => /^[A-Z]{2,}(?:-[A-Z0-9]+){1,3}$/.test(String(t).trim());

/** 인용 경로를 변경된 파일 경로와 짝짓는다. 정확히 같거나, 끝이 같거나(`dates.py` ↔ `app/utils/dates.py`). 못 찾으면 null. */
export function resolvePath(ref, paths) {
  const r = String(ref).replace(/^\.?\//, "");
  if (paths.includes(r)) return r;
  const hit = paths.filter((p) => p.endsWith("/" + r));
  return hit.length === 1 ? hit[0] : null;
}

/** 항목의 대표 파일: `근거:` 줄의 첫 인용 → 없으면 글 전체의 첫 인용. 변경 파일과 짝지어지면 그 경로를 쓴다. 없으면 "". */
export function primaryFile(raw, changedPaths = []) {
  const lines = String(raw).split("\n");
  const evidence = lines.find((l) => /^\s*(?:[-*+]\s+)?(?:\*\*)?근거(?:\*\*)?\s*[:：]/.test(l));
  const refs = (evidence ? extractRefs(evidence) : []).concat(extractRefs(raw));
  for (const r of refs) { const p = resolvePath(r.path, changedPaths); if (p) return p; }
  return refs.length ? refs[0].path : "";
}

// ───────────────────────── 처리 상태 표시 ─────────────────────────
// 지적마다 사용자가 정한 처리 상태. 고침·오탐은 "처리 끝", 나중에는 아직 열려 있는 것으로 센다.
export const STATES = { fixed: "고쳤어요", fp: "문제 아니에요", later: "나중에 볼게요" };
export const isDone = (state) => state === "fixed" || state === "fp";

const checksKey = (reviewId) => "checks:" + (reviewId || "none");

/** 이 리뷰에서 처리 상태를 정한 항목: Map(키 → "fixed"|"fp"|"later"). 예전 형식(키 배열)은 모두 "고쳤어요"로 읽는다. */
export function loadChecks(reviewId) {
  try {
    const raw = JSON.parse(sessionStorage.getItem(checksKey(reviewId)) || "[]");
    const pairs = Array.isArray(raw) ? raw.map((x) => (Array.isArray(x) ? x : [x, "fixed"])) : [];
    return new Map(pairs.filter(([, s]) => s in STATES));
  } catch { return new Map(); }
}

export function saveChecks(reviewId, map) {
  try { sessionStorage.setItem(checksKey(reviewId), JSON.stringify([...map])); } catch { /* 저장 못 해도 화면에서만 쓴다 */ }
}

export function clearChecks(reviewId) {
  try { sessionStorage.removeItem(checksKey(reviewId)); } catch { /* 무시 */ }
}
