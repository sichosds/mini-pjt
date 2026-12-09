// POST /query 클라이언트. 요청 필드는 question 하나뿐이다(제출 규약).
// question = "repo_url: <URL>" 줄 + "head_sha: <SHA>" 줄 + 빈 줄 + diff 텍스트

/** 메타 헤더 + 빈 줄 + diff 로 question 문자열을 조립한다. 값이 없는 헤더 줄은 넣지 않는다. */
export function buildQuestion({ repoUrl, headSha, diffText }) {
  const header = [];
  if (repoUrl) header.push(`repo_url: ${repoUrl}`);
  if (headSha) header.push(`head_sha: ${headSha}`);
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
export async function postQuery(question, { signal, url = "/query" } = {}) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json; charset=utf-8" },
    body: JSON.stringify({ question }),
    signal,
  });
  const text = await res.text();
  if (!res.ok) {
    throw new Error(`서버가 오류를 돌려줬습니다(HTTP ${res.status}). ${text.trim().slice(0, 300)}`);
  }
  let obj;
  try { obj = JSON.parse(text); }
  catch { throw new Error("서버 응답을 JSON 으로 읽지 못했습니다. 응답 앞부분: " + text.trim().slice(0, 200)); }
  return normalizeResponse(obj);
}
