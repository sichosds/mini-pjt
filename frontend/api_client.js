// POST /query 클라이언트. 요청 필드는 question 하나뿐이다(제출 규약).
// question = "repo_url: <URL>" 줄 + "head_sha: <SHA>" 줄 + 빈 줄 + diff 텍스트

// question 헤더: repo_url / head_sha / (선택) branch / author_mail / author_name. 값이 없는 줄은 통째로 뺀다.
// branch·author_* 는 접속 로그용 자기 신고 값이라 인증이 아니며, 서버는 없어도 예전처럼 동작한다.
const MAX_HEADER_VALUE = 200;

/** 헤더 값을 한 줄로 정리한다: 개행·제어문자를 공백으로 바꿔 합치고 앞뒤 공백을 지운 뒤 200자까지만 쓴다. */
function oneLine(v) {
  return String(v == null ? "" : v).replace(/[\u0000-\u001f\u007f\u2028\u2029]+/g, " ").replace(/\s+/g, " ").trim().slice(0, MAX_HEADER_VALUE).trim();
}

/** 메타 헤더 + 빈 줄 + diff 로 question 문자열을 조립한다. 값이 없는 헤더 줄은 넣지 않는다. */
export function buildQuestion({ repoUrl, headSha, branch, authorMail, authorName, diffText }) {
  const header = [];
  for (const [key, raw] of [["repo_url", repoUrl], ["head_sha", headSha], ["branch", branch], ["author_mail", authorMail], ["author_name", authorName]]) {
    const v = oneLine(raw);
    if (v) header.push(`${key}: ${v}`);
  }
  return header.join("\n") + "\n\n" + diffText;
}

/** 응답을 규약 모양(answer, contexts, trace 세 키)으로 맞춘다. */
function normalizeResponse(obj) {
  const o = obj && typeof obj === "object" ? obj : {};
  return {
    answer: typeof o.answer === "string" ? o.answer : "",
    contexts: Array.isArray(o.contexts) ? o.contexts : [],
    trace: Array.isArray(o.trace) ? o.trace : [],
  };
}

/**
 * 리뷰를 요청한다. 타임아웃은 걸지 않는다(서버 상한 60분). 서버는 작업 중 15초마다 JSON 앞에 공백을 흘리므로
 * res.json() 대신 text() 로 끝까지 읽은 뒤 JSON.parse 한다(JSON 앞 공백은 허용).
 * 사용자가 취소하려면 signal 을 넘긴다.
 * @returns {Promise<{answer:string, contexts:Array, trace:Array}>}
 */
export async function postQuery(question, { signal, url = "/query", requestId } = {}) {
  const headers = { "Content-Type": "application/json; charset=utf-8" };
  if (requestId) headers["X-Request-Id"] = requestId; // 진행 단계 조회용 식별자(본문·응답 형식은 그대로)
  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify({ question }),
    signal,
  });
  const text = await res.text();
  if (!res.ok) {
    // 413·422·429 등은 본문이 규약 JSON 이고 answer 에 안내문이 있다. 그것을 보여 주고, 서버 꺼짐 안내는 붙이지 않는다
    let msg = "";
    try { msg = normalizeResponse(JSON.parse(text)).answer; } catch { /* JSON 이 아니면 아래 일반 문구 */ }
    const err = new Error(msg || `서버가 오류를 돌려줬습니다(HTTP ${res.status}). ${text.trim().slice(0, 300)}`);
    err.status = res.status;
    err.retryAfter = Number(res.headers.get("Retry-After")) || 0;
    err.serverMessage = !!msg;
    throw err;
  }
  let obj;
  try { obj = JSON.parse(text); }
  catch { throw new Error("서버 응답을 JSON 으로 읽지 못했습니다. 응답 앞부분: " + text.trim().slice(0, 200)); }
  return normalizeResponse(obj);
}

/** 서버의 기본 본문 상한(MAX_REQUEST_BYTES 기본 10MB). 보내기 전에 크기를 미리 확인하는 데 쓴다. */
export const MAX_BODY_BYTES = 10 * 1024 * 1024;

/** 요청 본문(JSON)의 바이트 수. */
export function requestBytes(question) {
  return new Blob([JSON.stringify({ question })]).size;
}

/** 요청 식별자(영문·숫자 32자). http(사내망)에서는 crypto.randomUUID 가 없을 수 있어 getRandomValues 로 만든다. */
export function newRequestId() {
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

/**
 * 서버가 알려 주는 리뷰 진행 상태를 읽는다(GET /progress/{id}).
 * 모르는 id(아직 요청이 도착하기 전이거나 기록이 지워짐)는 null 을 돌려준다. 그 밖의 실패는 던진다.
 * @returns {Promise<null|{state:string, queue_position:number, elapsed_sec:number, stages:Array<{key:string,label:string,status:string}>, detail:string}>}
 */
export async function fetchProgress(requestId, { signal } = {}) {
  const res = await fetch(`/progress/${encodeURIComponent(requestId)}`, { cache: "no-store", signal });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const o = await res.json();
  return {
    state: typeof o.state === "string" ? o.state : "running",
    elapsed_sec: Number(o.elapsed_sec) || 0,
    queue_position: Number(o.queue_position) || 0, // state 가 queued 일 때만 1 이상(1 = 다음 차례)
    stages: Array.isArray(o.stages) ? o.stages.filter((s) => s && typeof s.label === "string") : [],
    detail: typeof o.detail === "string" ? o.detail : "",
  };
}

/**
 * 후속 질문 응답을 한 곳에서 해석한다. 모양이 조금 달라져도 화면 코드는 이 결과만 본다.
 * 404·409·429 도 본문은 같은 네 키(answer, contexts, trace, meta)이고 answer 에 안내문이 들어 있다.
 * @returns {{status:number, answer:string, contexts:Array, trace:Array, inScope:boolean, reason:string, turn:(number|null), maxTurns:(number|null), expiresInSec:(number|null)}}
 */
function normalizeFollowup(status, obj) {
  const o = obj && typeof obj === "object" ? obj : {};
  const m = o.meta && typeof o.meta === "object" ? o.meta : {};
  const num = (v) => (Number.isFinite(Number(v)) && v !== null && v !== "" ? Number(v) : null);
  return {
    status,
    answer: typeof o.answer === "string" ? o.answer : "",
    contexts: Array.isArray(o.contexts) ? o.contexts : [],
    trace: Array.isArray(o.trace) ? o.trace : [],
    inScope: m.in_scope !== false,
    reason: typeof m.reason === "string" ? m.reason : "", // ok | out_of_scope | injection | input | locked | missing | busy | limit | rate
    turn: num(m.turn),
    maxTurns: num(m.max_turns),
    expiresInSec: num(m.expires_in_sec),
  };
}

/**
 * 후속 질문을 보낸다(POST /followup). 타임아웃은 걸지 않는다. 앞쪽 공백이 흐를 수 있어 text() 로 읽은 뒤 JSON.parse 한다.
 * 200·403·404·409·429 는 throw 하지 않고 status 와 함께 돌려준다. 그 밖의 상태나 JSON 이 아닌 응답은 던진다.
 */
export async function postFollowup(reviewId, question, { signal } = {}) {
  const res = await fetch("/followup", {
    method: "POST",
    headers: { "Content-Type": "application/json; charset=utf-8" },
    body: JSON.stringify({ review_id: reviewId, question }),
    signal,
  });
  const text = await res.text();
  let obj = null;
  try { obj = JSON.parse(text); } catch { /* 아래에서 처리 */ }
  if (![200, 403, 404, 409, 429].includes(res.status) || obj === null) {
    throw new Error(`서버가 오류를 돌려줬습니다(HTTP ${res.status}). ${text.trim().slice(0, 200)}`);
  }
  return normalizeFollowup(res.status, obj);
}

/**
 * 이 리뷰의 기존 대화를 읽는다(GET /followup/{id}). 기록이 없거나 만료되면 null.
 * @returns {Promise<null|{turns:Array<{question:string,answer:string}>, locked:boolean, turnsUsed:number, maxTurns:number, expiresInSec:(number|null)}>}
 */
export async function fetchFollowup(reviewId, { signal } = {}) {
  const res = await fetch(`/followup/${encodeURIComponent(reviewId)}`, { cache: "no-store", signal });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const o = await res.json();
  const turns = Array.isArray(o.turns) ? o.turns.filter((t) => t && typeof t.question === "string").map((t) => ({ question: t.question, answer: typeof t.answer === "string" ? t.answer : "" })) : [];
  return {
    turns,
    locked: o.locked === true, // 차단된 질문이 쌓여 후속 질문이 잠긴 리뷰(대화 열람은 가능)
    turnsUsed: Number.isFinite(Number(o.turns_used)) ? Number(o.turns_used) : turns.length,
    maxTurns: Number(o.max_turns) || 15,
    expiresInSec: Number.isFinite(Number(o.expires_in_sec)) ? Number(o.expires_in_sec) : null,
  };
}

/**
 * 서버가 살아 있는지 본다(GET /health). 응답이 오면(5xx 제외) 연결된 것으로 본다.
 * 60분짜리 리뷰를 보내고 나서야 연결 오류를 알게 되는 일을 줄이려고 요청 전에 부른다.
 */
export async function checkServer(timeoutMs = 4000) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  const t0 = performance.now();
  try {
    const res = await fetch("/health", { cache: "no-store", signal: ctl.signal });
    return { ok: res.status < 500, ms: Math.round(performance.now() - t0) };
  } catch {
    return { ok: false, ms: Math.round(performance.now() - t0) };
  } finally {
    clearTimeout(timer);
  }
}
