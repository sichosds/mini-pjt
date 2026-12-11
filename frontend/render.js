// 결과 렌더링. answer 는 마크다운 텍스트이므로 항상 HTML 이스케이프한 뒤 제한된 문법만 변환한다
// (제목·목록·표·코드 블록·굵게·인라인 코드). 서버가 보낸 문자열을 innerHTML 로 그대로 넣지 않는다.

import { findingKey, primaryFile, STATES, isDone } from "./findings.js";
import { openMenu } from "./menu.js";

/** HTML 이스케이프. */
export function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

// 심각도 → 배지 색: 상=red, 중·하=회색 (small · weak)
// 색은 위험 신호에만 쓴다: 치명적(상)만 빨강, 나머지는 회색
const SEV_COLOR = { "상": "red", "중": "elephant", "하": "elephant" };
const badge = (sev) => `<span class="badge badge--small badge--weak badge--${SEV_COLOR[sev]}" data-sev="${sev}" title="심각도 ${sev}">${sev}</span>`;

/** 이스케이프된 한 줄 안의 인라인 문법을 변환한다. 심각도 표기([상], (심각도: 중), 심각도: 하)는 배지로 바꾼다. */
function inline(escaped) {
  return escaped
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    // 한 번만 훑는다(이미 만든 배지 속 문자열을 다시 치환하지 않도록 정규식 하나로 처리)
    .replace(SEV_RE, (_, a, b, c) => badge(a || b || c));
}
const SEV_RE = /[\[(【]\s*(?:심각도\s*[:：]?\s*)?(상|중|하)\s*[\])】]|<strong>(상|중|하)<\/strong>|심각도\s*[:：]?\s*(상|중|하)(?![가-힣])/g;

/** 마크다운 일부를 안전한 HTML 로 바꾼다. */
export function mdToHtml(text) {
  const lines = String(text).replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let i = 0, para = [], list = null;
  const flushPara = () => { if (para.length) { out.push("<p>" + para.map((l) => inline(esc(l))).join("<br>") + "</p>"); para = []; } };
  const flushList = () => { if (list) { out.push(`</${list}>`); list = null; } };
  while (i < lines.length) {
    const line = lines[i];
    if (/^\s*```/.test(line)) { // 코드 블록
      flushPara(); flushList();
      const buf = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      out.push("<pre><code>" + esc(buf.join("\n")) + "</code></pre>");
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line)) { // 표
      flushPara(); flushList();
      const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(lines[i++]);
      const cells = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const isSep = (r) => /^[\s|:-]+$/.test(r);
      const body = rows.filter((r) => !isSep(r)).map(cells);
      if (body.length) {
        const [head, ...rest] = body;
        out.push("<table><thead><tr>" + head.map((c) => `<th>${inline(esc(c))}</th>`).join("") + "</tr></thead><tbody>" +
          rest.map((r) => "<tr>" + r.map((c) => `<td>${inline(esc(c))}</td>`).join("") + "</tr>").join("") + "</tbody></table>");
      }
      continue;
    }
    const h = line.match(/^\s{0,3}(#{1,6})\s+(.*)$/);
    if (h) { flushPara(); flushList(); const lv = Math.min(6, h[1].length + 2); out.push(`<h${lv}>${inline(esc(h[2]))}</h${lv}>`); i++; continue; }
    const li = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
    if (li) {
      flushPara();
      const tag = /\d/.test(li[2]) ? "ol" : "ul";
      if (list !== tag) { flushList(); out.push(`<${tag}>`); list = tag; }
      const depth = Math.min(3, Math.floor(li[1].replace(/\t/g, "  ").length / 2));
      const task = li[3].match(/^\[( |x|X)\]\s+(.*)$/); // 작업 목록(- [ ] / - [x])은 ☐ ☑ 로 보여 준다
      out.push(`<li${depth ? ` class="d${depth}"` : ""}>${task ? (task[1] === " " ? "☐ " : "☑ ") + inline(esc(task[2])) : inline(esc(li[3]))}</li>`);
      i++;
      continue;
    }
    if (!line.trim()) { flushPara(); flushList(); i++; continue; }
    flushList();
    para.push(line);
    i++;
  }
  flushPara(); flushList();
  return out.join("\n");
}

// ───────────────────────── 4개 섹션 나누기 ─────────────────────────
export const SECTIONS = [
  { key: "summary", title: "변경 요약", re: /요약/ },
  { key: "impact", title: "영향 범위", re: /영향/ },
  { key: "missing", title: "누락 의심", re: /누락/ },
  { key: "rules", title: "규칙 위반", re: /위반/ },
];

/** 한 줄이 섹션 제목이면 해당 섹션 key 를, 아니면 null 을 돌려준다. (제목은 짧고 키워드를 포함해야 한다) */
function sectionKeyOf(line) {
  const m = line.match(/^\s{0,3}(?:#{1,6}\s*|\*\*|__)?\s*(?:\d+[.)]\s*|[①②③④]\s*|[가-하]\.\s*)?(.*?)\s*(?:\*\*|__)?\s*[:：]?\s*$/);
  if (!m) return null;
  const title = m[1].replace(/[*_`#]/g, "").trim();
  if (!title || title.length > 30) return null;
  const isHeading = /^\s{0,3}#{1,6}\s/.test(line) || /^\s*(\*\*|__).+(\*\*|__)\s*[:：]?\s*$/.test(line) || /^\s*(\d+[.)]|[①②③④])\s*\S/.test(line);
  if (!isHeading) return null;
  const hit = SECTIONS.find((s) => s.re.test(title));
  return hit ? hit.key : null;
}

/** answer 를 {preamble, sections:{key:본문}} 로 나눈다. 제목을 하나도 못 찾으면 sections 가 비어 있다. */
export function splitSections(answer) {
  const sections = {};
  let preamble = [], cur = null;
  for (const line of String(answer).replace(/\r\n/g, "\n").split("\n")) {
    const key = sectionKeyOf(line);
    if (key && !(key in sections)) { cur = key; sections[key] = []; continue; }
    (cur ? sections[cur] : preamble).push(line);
  }
  for (const k of Object.keys(sections)) sections[k] = sections[k].join("\n").trim();
  return { preamble: preamble.join("\n").trim(), sections };
}

// ───────────────────────── DOM 조립 (목록 머리글 · 구분선 · 접이식 행) ─────────────────────────
export function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k === "html") e.innerHTML = v; // 이스케이프된 HTML 만 넣는다(mdToHtml 결과)
    else e.setAttribute(k, v);
  }
  for (const kid of kids) if (kid != null) e.append(kid);
  return e;
}

/** 이스케이프된 HTML 안의 심각도 배지 개수. */
function countSeverity(html) {
  const c = { "상": 0, "중": 0, "하": 0 };
  for (const m of html.matchAll(/data-sev="(상|중|하)"/g)) c[m[1]]++;
  return c;
}

const sevSummary = (c) => ["상", "중", "하"].filter((k) => c[k]).map((k) => badge(k) + `<span>${c[k]}</span>`).join(" ");

/** answer 전체의 심각도 개수(상·중·하). 결과 페이지 상단 요약에 쓴다. */
export function severityCounts(answer) { return countSeverity(mdToHtml(answer || "")); }

// ───────────────────────── 새 리뷰 형식: 요약 / 발견 사항(치명적·개선사항·사소한 사항) / 결론 ─────────────────────────
// 서버(백엔드)가 이 형식으로 답하면 아래 파서가 알아본다. 제목은 `###`·`**굵게**`·`1.` 표기를 모두 받고,
// `**요약**: 내용` 처럼 제목 뒤에 본문이 붙어도 읽는다. 제목을 못 찾으면 위의 4섹션 렌더링으로 돌아간다.
const V2 = [
  ["summary", "요약"],
  ["findings", "발견\\s*사항"],
  ["critical", "치명적"],
  ["improve", "개선\\s*사항"],
  ["minor", "사소한\\s*사항"],
  ["conclusion", "결론(?:\\s*(?:및|과|\\/)\\s*권장\\s*사항)?"],
  ["notes", "참고\\s*[·ㆍ・,/]?\\s*한계"],
];
const V2_ALT = V2.map(([k, p]) => `(?<${k}>${p})`).join("|");
const PAREN = "(?:\\s*[\\(（\\[][^)）\\]]*[)）\\]])?"; // "치명적 (Critical)", "치명적 (2건)"
const V2_ONLY = new RegExp(`^(?:${V2_ALT})${PAREN}\\s*(?:\\*\\*|__)?\\s*[:：]?\\s*$`); // 제목만 있는 줄
const V2_REST = new RegExp(`^(?:${V2_ALT})${PAREN}\\s*(?:(?:\\*\\*|__)\\s*[:：]?|[:：]\\s*(?:\\*\\*|__)?)\\s*(?<rest>\\S.*)$`); // 제목 뒤에 본문이 붙은 줄

/** 한 줄이 새 형식의 제목이면 {key, rest, isItem}, 아니면 null. 제목 표기(#, 굵게, 번호)가 없는 일반 문장은 제목이 아니다. */
function v2Heading(line) {
  let t = line.trim();
  const hash = /^#{1,6}\s*/.test(t);
  t = t.replace(/^#{1,6}\s*/, "");
  const li = t.match(/^([-*+]|\d+[.)])\s+/);
  const numbered = !!(li && /\d/.test(li[1]));
  if (li) t = t.slice(li[0].length);
  const bold = /^(\*\*|__)/.test(t);
  if (!hash && !bold && !numbered) return null;
  t = t.replace(/^(\*\*|__)/, "").replace(/^[^\p{L}\p{N}]+/u, ""); // 앞쪽 굵게 표시·이모지 제거
  for (const re of [V2_ONLY, V2_REST]) {
    const m = t.match(re);
    if (!m) continue;
    const key = V2.map(([k]) => k).find((k) => m.groups[k] != null);
    return { key, rest: (m.groups.rest || "").replace(/(\*\*|__)\s*$/, "").trim(), isItem: !!li };
  }
  return null;
}

const NONE_RE = /^[-*\s]*(?:해당\s*)?(?:사항\s*)?(?:은\s*|이\s*)?(?:없음|없습니다|없어요|없다)[.\s]*$/;

/** 본문을 최상위 목록 항목 단위로 나눈다(들여쓴 줄은 앞 항목에 붙는다). 목록이 없으면 통째로 한 항목. */
function splitItems(body) {
  const items = [];
  let cur = [];
  const push = () => { if (cur.join("").trim()) items.push(cur); cur = []; };
  for (const l of String(body).split("\n")) {
    const m = l.match(/^([-*+]|\d+[.)])\s+(.*)$/);
    if (m) { push(); cur = [m[2]]; } else cur.push(l);
  }
  push();
  return items.map((a) => a.join("\n").trim());
}

/** 승인/변경 요청을 결론 글에서 읽는다. 승인 불가·보류 같은 표현은 변경 요청으로 본다. 못 읽으면 null. */
function detectVerdict(text) {
  const t = String(text || "").replace(/[*_`#]/g, "").trim();
  if (/^변경\s*요청/.test(t)) return "request"; // 계약: 결론은 **승인** 또는 **변경 요청** 으로 시작한다
  if (/^승인(?!\s*(?:불가|보류|거부))/.test(t)) return "approve";
  const req = t.search(/변경\s*요청|수정\s*요청|승인\s*(?:불가|보류|거부|할\s*수\s*없|하지\s*(?:않|못))|request\s*changes/i);
  const app = t.search(/승인|approve/i);
  if (req < 0 && app < 0) return null;
  return req >= 0 && (app < 0 || req <= app) ? "request" : "approve";
}

/** 새 형식이면 {preamble, summary, intro, groups:{critical,improve,minor}:[항목…], counts, conclusion, verdict}, 아니면 null. */
export function parseReview(answer) {
  const bodies = {};
  const preamble = [];
  let cur = null;
  for (const line of String(answer || "").replace(/\r\n/g, "\n").split("\n")) {
    const h = v2Heading(line);
    if (h) {
      cur = h.key;
      (bodies[cur] ||= []);
      if (h.rest) bodies[cur].push(h.isItem ? "- " + h.rest : h.rest);
      continue;
    }
    (cur ? bodies[cur] : preamble).push(line);
  }
  if (!["findings", "critical", "improve", "minor", "conclusion"].some((k) => k in bodies)) return null; // 요약만 있으면 옛 형식으로 본다
  const text = (k) => (bodies[k] || []).join("\n").trim();
  const groups = {}, counts = {};
  for (const k of ["critical", "improve", "minor"]) {
    const body = text(k);
    groups[k] = !body || NONE_RE.test(body) ? [] : splitItems(body);
    counts[k] = groups[k].length;
  }
  const conclusion = text("conclusion");
  return { preamble: preamble.join("\n").trim(), summary: text("summary"), hasSummary: "summary" in bodies, intro: text("findings"),
    groups, counts, conclusion, notes: text("notes"), verdict: detectVerdict(conclusion), present: Object.keys(bodies) };
}

// 항목 첫 줄 끝의 `관점 · 유형`(백틱)을 떼어 낸다. 관점·유형이 계약 목록에 없으면 떼지 않고 그대로 둔다.
export const PERSPECTIVES = ["정확성", "유지보수성", "가독성", "효율성", "보안", "엣지 케이스·오류 처리"];
const TYPES = ["영향 범위", "누락 의심", "규칙 위반"];
const norm = (x) => x.replace(/\s+/g, "").replace(/[·ㆍ・,/]/g, "");
export function splitTags(md) {
  const nl = md.indexOf("\n");
  const first = nl < 0 ? md : md.slice(0, nl), rest = nl < 0 ? "" : md.slice(nl);
  const m = first.match(/\s*`([^`·]+?)\s*[·ㆍ・]\s*([^`]+?)`\s*$/);
  if (!m) return { persp: "", type: "", md };
  const persp = PERSPECTIVES.find((x) => norm(x) === norm(m[1])) || "";
  const type = TYPES.find((x) => norm(x) === norm(m[2])) || "";
  if (!persp && !type) return { persp: "", type: "", md };
  return { persp, type, md: first.slice(0, m.index) + rest };
}

export const GROUPS = [
  { key: "critical", title: "치명적", color: "red", desc: "버그, 보안 문제, breaking change" },
  { key: "improve", title: "개선사항", color: "elephant", desc: "코드 품질, 성능 향상 제안" },
  { key: "minor", title: "사소한 사항", color: "elephant", desc: "포맷팅, 경미한 스타일 문제" },
];
const STATUS_LABEL = { added: ["추가", "elephant"], modified: ["수정", "elephant"], deleted: ["삭제", "red"] };
export const VERDICT = { approve: { label: "승인", color: "green" }, request: { label: "변경 요청", color: "red" } };

/** 결과 페이지 상단 요약: {format, verdict, counts} (새 형식) 또는 {format:"v1", sev} (옛 4섹션 형식). */
export function reviewOverview(answer) {
  const r = parseReview(answer);
  return r ? { format: "v2", verdict: r.verdict, counts: r.counts } : { format: "v1", sev: severityCounts(answer) };
}

/** reviewOverview 결과를 배지 HTML 로 만든다. */
export function overviewBadgesHtml(ov) {
  if (ov.format === "v2") {
    const v = ov.verdict && VERDICT[ov.verdict];
    return (v ? `<span class="badge badge--large badge--fill badge--${v.color}" data-verdict="${ov.verdict}">${v.label}</span>` : "") +
      GROUPS.map((g) => `<span class="badge badge--medium badge--weak badge--${g.color}">${g.title} ${ov.counts[g.key]}</span>`).join("");
  }
  return ["상", "중", "하"].filter((k) => ov.sev[k]).map((k) => `<span class="badge badge--medium badge--weak badge--${SEV_COLOR[k]}">심각도 ${k} ${ov.sev[k]}</span>`).join("");
}

/** 이스케이프 + 인라인 문법(굵게·코드·심각도 배지)을 적용한 HTML. 한 줄짜리 문자열용. */
const inlineHtml = (text) => inline(esc(text));

// 항목 본문의 "라벨: 값" 줄은 표 행(왼쪽 라벨 · 오른쪽 내용)로, 그 밖의 줄은 본문으로 보여 준다.
const LABELS = ["설명", "근거", "제안", "이유", "영향", "수정 제안", "권장", "참고"];
const LABEL_RE = new RegExp("^\\s*(?:[-*+]|\\d+[.)])\\s+(?:\\*\\*|__)?(" + LABELS.map((x) => x.replace(" ", "\\s*")).join("|") + ")(?:\\*\\*|__)?\\s*[:：]\\s*(?:\\*\\*|__)?\\s*(.*)$");

/** 항목 마크다운을 {title, bold, rows:[{label,value}], extra} 로 나눈다. 첫 줄이 제목이다. */
function splitFinding(md) {
  const nl = md.indexOf("\n");
  let title = (nl < 0 ? md : md.slice(0, nl)).trim();
  const rest = nl < 0 ? [] : md.slice(nl + 1).split("\n");
  const rows = [], extra = [];
  for (const l of rest) {
    const m = l.match(LABEL_RE);
    if (m) { rows.push({ label: m[1].replace(/\s+/g, " "), value: m[2] }); continue; }
    if (rows.length && l.trim() && !/^\s*([-*+]|\d+[.)])\s/.test(l)) { rows[rows.length - 1].value += "\n" + l.trim(); continue; }
    extra.push(l);
  }
  const bold = /^(\*\*|__).+?\1/.test(title);
  if (bold) title = title.replace(/^(\*\*|__)(.+?)\1/, "$2");
  return { title, bold, rows, extra: extra.join("\n").trim() };
}

/**
 * 발견 항목 한 건(목록 행 모양의 제목 + 표 행 줄들).
 * ctx.checks(Map 키 → 처리 상태)가 있으면 "처리하기" 버튼을 붙인다.
 * opts.sev 가 있으면(파일별 보기) 등급 배지를 앞에 둔다.
 */
function findingEl(raw, ctx = {}, opts = {}) {
  const t = splitTags(raw);
  const s = splitFinding(t.md);
  const key = findingKey(raw);
  const f = el("div", { class: "finding", "data-persp": t.persp, "data-type": t.type, "data-key": key });
  // 머리 줄: 제목(왼쪽) + 처리 버튼(오른쪽), 그 아래 메타 줄(등급 배지 · 관점 · 유형)
  const head = el("div", { class: "finding__head" },
    el("div", { class: "finding__title" + (s.bold ? "" : " finding__title--plain"), html: inlineHtml(s.title) }));
  const metaParts = [t.persp, t.type].filter(Boolean);
  const tags = el("div", { class: "finding__tags" },
    opts.sev ? el("span", { class: `badge badge--small badge--weak badge--${opts.sev.color}` }, opts.sev.title) : null,
    metaParts.length ? el("span", { class: "finding__meta" }, ...metaParts.map((x) => el("span", {}, x))) : null);
  if (ctx.checks) {
    // 처리 상태 버튼: 누르면 메뉴가 열려 고쳤어요 / 문제 아니에요(오탐) / 나중에 볼게요 중 하나를 고른다.
    const btn = el("button", { type: "button", class: "btn btn--small btn--weak finding__state", "aria-haspopup": "menu", "aria-expanded": "false" });
    const paint = () => {
      const st = ctx.checks.get(key) || "";
      f.dataset.state = st;
      f.dataset.done = isDone(st) ? "1" : "0";
      btn.classList.toggle("btn--primary", st === "fixed");
      btn.classList.toggle("btn--dark", st !== "fixed");
      btn.textContent = st ? STATES[st] : "처리하기";
      btn.setAttribute("aria-label", st ? `처리 상태: ${STATES[st]}. 바꾸려면 누르세요` : "이 지적 처리하기");
    };
    btn.addEventListener("click", () => {
      const cur = ctx.checks.get(key) || "";
      openMenu(btn, {
        header: "이 지적은",
        items: [...Object.entries(STATES).map(([value, label]) => ({ value, label, selected: cur === value })), ...(cur ? [{ value: "", label: "처리 안 한 상태로 되돌리기" }] : [])],
        onPick: (value) => { if (ctx.onCheck) ctx.onCheck(key, value); paint(); },
      });
    });
    paint();
    head.append(btn);
  }
  f.append(head);
  if (tags.children.length) f.append(tags);
  // 본문: 설명은 줄글, 근거는 작은 라벨 + 값, 제안은 옅은 상자, 그 밖의 라벨은 근거와 같은 모양
  // 넓은 화면에서는 왼쪽(설명·그 밖의 본문)과 오른쪽(근거·제안)으로 나눠 보여 준다(app.css 의 .finding__body)
  const text = el("div", { class: "finding__text" }), ref = el("div", { class: "finding__ref" });
  for (const r of s.rows) {
    const kind = r.label === "설명" ? "desc" : /제안|권장/.test(r.label) ? "tip" : "ev";
    const value = el("div", { class: "table-row__right", html: inlineHtml(r.value).replace(/\n/g, "<br>") });
    (kind === "desc" ? text : ref).append(el("div", { class: `table-row table-row--${kind}` }, kind === "desc" ? null : el("div", { class: "table-row__left" }, r.label), value));
  }
  if (s.extra) text.append(el("div", { class: "md", html: mdToHtml(s.extra) }));
  if (text.children.length || ref.children.length) {
    const body = el("div", { class: "finding__body" + (text.children.length && ref.children.length ? " finding__body--split" : "") });
    if (text.children.length) body.append(text);
    if (ref.children.length) body.append(ref);
    f.append(body);
  }
  return f;
}

/** 선택 표시(알약·밑줄)를 대상 버튼 위치로 옮긴다. 폭은 애니메이션하지 않고 transform 의 translateX·scaleX 로만 움직인다.
 *  움직임이 끝나면 늘어난 모양이 남지 않도록 실제 폭·위치로 되돌려 놓는다(그때는 전환 없이 즉시). animate=false 면 바로 놓는다. */
function slideTo(node, target, animate) {
  const x = target.offsetLeft, w = target.offsetWidth;
  const settle = () => {
    node.style.transition = "none";
    node.style.width = w + "px";
    node.style.transform = `translateX(${x}px)`;
    node.getBoundingClientRect(); // 전환 없이 반영되도록 한 번 읽어 확정한다
    node.style.transition = "";
    node._w = w;
  };
  if (node._settle) node.removeEventListener("transitionend", node._settle);
  node._settle = null;
  if (!animate || !node._w || node.style.opacity !== "1") settle();
  else {
    node.style.transform = `translateX(${x}px) scaleX(${w / node._w})`;
    node._settle = settle;
    node.addEventListener("transitionend", settle, { once: true });
  }
  node.style.opacity = "1";
}

/** 분할 선택(size small, alignment fluid): role=radiogroup/radio, 흰 썸이 선택 항목으로 미끄러진다. */
export function segmented(items, label, onChange) {
  const root = el("div", { class: "seg", role: "radiogroup", "aria-label": label });
  const thumb = el("div", { class: "seg__thumb", "aria-hidden": "true" });
  root.append(thumb);
  const btns = items.map((it, i) => {
    const b = el("button", { type: "button", class: "seg__item", role: "radio", "data-value": it.value, "aria-checked": String(i === 0), tabindex: i === 0 ? "0" : "-1" }, it.label);
    root.append(b);
    return b;
  });
  const place = (animate) => {
    const b = btns.find((x) => x.getAttribute("aria-checked") === "true");
    if (!b || !b.offsetWidth) return;
    slideTo(thumb, b, animate === true);
  };
  const select = (i, focus) => {
    btns.forEach((b, j) => { b.setAttribute("aria-checked", String(i === j)); b.tabIndex = i === j ? 0 : -1; });
    place(true);
    if (focus) btns[i].focus();
    onChange(items[i].value);
  };
  btns.forEach((b, i) => {
    b.addEventListener("click", () => select(i));
    b.addEventListener("keydown", (e) => {
      const next = e.key === "ArrowRight" || e.key === "ArrowDown" ? (i + 1) % btns.length : e.key === "ArrowLeft" || e.key === "ArrowUp" ? (i - 1 + btns.length) % btns.length : null;
      if (next != null) { e.preventDefault(); select(next, true); }
    });
  });
  if (typeof ResizeObserver === "function") new ResizeObserver(() => place()).observe(root);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => place());
  return root;
}

/** 탭(size large): role=tablist/tab, 선택 탭 아래에 밑줄이 미끄러진다. 보는 방식 전환에 쓴다. */
export function tabs(items, label, onChange) {
  const root = el("div", { class: "tabs", role: "tablist", "aria-label": label });
  const bar = el("div", { class: "tabs__bar", "aria-hidden": "true" });
  root.append(bar);
  const btns = items.map((it, i) => {
    const b = el("button", { type: "button", class: "tabs__item", role: "tab", "aria-selected": String(i === 0), tabindex: i === 0 ? "0" : "-1" }, it.label);
    root.append(b);
    return b;
  });
  const place = (animate) => {
    const b = btns.find((x) => x.getAttribute("aria-selected") === "true");
    if (!b || !b.offsetWidth) return;
    slideTo(bar, b, animate === true);
  };
  const select = (i, focus) => {
    btns.forEach((b, j) => { b.setAttribute("aria-selected", String(i === j)); b.tabIndex = i === j ? 0 : -1; });
    place(true);
    if (focus) btns[i].focus();
    onChange(items[i].value);
  };
  btns.forEach((b, i) => {
    b.addEventListener("click", () => select(i));
    b.addEventListener("keydown", (e) => {
      const next = e.key === "ArrowRight" ? (i + 1) % btns.length : e.key === "ArrowLeft" ? (i - 1 + btns.length) % btns.length : null;
      if (next != null) { e.preventDefault(); select(next, true); }
    });
  });
  if (typeof ResizeObserver === "function") new ResizeObserver(() => place()).observe(root);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => place());
  return root;
}

/**
 * 새 형식 리뷰를 그린다. ctx(모두 선택): files(변경 파일 목록), checks(Set, "고쳤어요" 표시), onChecksChange(set),
 * top(요약 위에 둘 노드), onDrawn(발견 사항 영역) — 다시 그릴 때마다 불린다.
 */
function renderReviewV2(container, r, ctx = {}) {
  container.className = "review-v2";
  const main = el("div", { class: "review-v2__main" });
  const side = el("aside", { class: "review-v2__side", "aria-label": "결론" });
  if (r.preamble) {
    main.append(el("div", { class: "notice" }, el("span", { class: "badge badge--small badge--weak badge--elephant" }, "안내"), el("div", { class: "md", style: "padding:0", html: mdToHtml(r.preamble) })));
  }
  if (ctx.top) main.append(ctx.top);
  // 요약
  main.append(el("section", { class: "card review-card review-card--summary", "aria-label": "요약" },
    el("div", { class: "list-header" }, el("h2", { class: "list-header__title" }, "요약")),
    r.summary ? el("div", { class: "md", html: mdToHtml(r.summary) }) : el("p", { class: "empty" }, r.hasSummary ? "해당 없음" : "응답에 이 항목이 없어요.")));
  // 발견 사항 — 치명적 / 개선사항 / 사소한 사항 (목록 머리글 로 나누고, 묶음 사이는 구분선 height16)
  // 보는 방식은 등급별(기본) / 파일별. 관점 필터와 "안 고친 것만"은 두 방식에 똑같이 적용된다.
  const paths = (ctx.files || []).map((e) => e.path);
  const total = GROUPS.reduce((n, g) => n + r.counts[g.key], 0);
  const all = [];
  GROUPS.forEach((g, rank) => r.groups[g.key].forEach((raw) => all.push({ raw, g, rank, key: findingKey(raw), file: primaryFile(raw, paths) })));
  const checks = ctx.checks || null;
  const state = { view: "grade", persp: "", open: false, folded: new Set() };
  const countEl = el("div", { class: "list-header__right" });
  const updateCount = () => {
    const done = checks ? all.filter((x) => isDone(checks.get(x.key))).length : 0;
    const fp = checks ? all.filter((x) => checks.get(x.key) === "fp").length : 0;
    countEl.textContent = checks && total ? `총 ${total}건, 처리 ${done}${fp ? `(오탐 ${fp})` : ""}` : `총 ${total}건`;
  };
  const findings = el("section", { class: "card review-card review-card--findings", "aria-label": "발견 사항" },
    el("div", { class: "list-header" }, el("h2", { class: "list-header__title" }, "발견 사항"), countEl));
  if (r.intro) findings.append(el("div", { class: "md", html: mdToHtml(r.intro) }));
  const body = el("div", { class: "findings-body" });
  const applyFilters = () => {
    const filtering = !!state.persp || state.open;
    body.querySelectorAll(".finding").forEach((f) => { f.hidden = (!!state.persp && f.dataset.persp !== state.persp) || (state.open && f.dataset.done === "1"); });
    body.querySelectorAll(".finding-group").forEach((g) => { g.hidden = filtering && !g.querySelector(".finding:not([hidden])"); });
  };
  const ctxFor = {
    ...ctx,
    onCheck: (key, value) => {
      if (value) checks.set(key, value); else checks.delete(key);
      if (ctx.onChecksChange) ctx.onChecksChange(checks);
      updateCount();
      applyFilters();
    },
  };
  const drawGrade = () => {
    for (const g of GROUPS) {
      const items = all.filter((x) => x.g === g);
      const grp = el("div", { class: `finding-group finding-group--${g.key}` },
        el("div", { class: "list-header" },
          el("h3", { class: "list-header__title" }, g.title),
          el("div", { class: "list-header__right" }, el("span", { class: `badge badge--medium badge--weak badge--${g.color}` }, `${items.length}건`))),
        el("div", { class: "list-header__desc" }, g.desc));
      if (items.length) items.forEach((x) => grp.append(findingEl(x.raw, ctxFor)));
      else grp.append(el("p", { class: "empty" }, "해당 사항 없음"));
      body.append(grp);
    }
  };
  const drawFiles = () => {
    const byFile = new Map();
    for (const x of all) { const k = x.file || ""; if (!byFile.has(k)) byFile.set(k, []); byFile.get(k).push(x); }
    const groups = [...byFile.entries()].sort((a, b) =>
      Math.min(...a[1].map((x) => x.rank)) - Math.min(...b[1].map((x) => x.rank)) || b[1].length - a[1].length || String(a[0]).localeCompare(String(b[0])));
    for (const [file, items] of groups) {
      const entry = (ctx.files || []).find((e) => e.path === file);
      const slash = file.lastIndexOf("/");
      const st = entry ? STATUS_LABEL[entry.status] : null;
      const folded = state.folded.has(file);
      const head = el("div", { class: "list-header list-header--toggle", role: "button", tabindex: "0", "aria-expanded": String(!folded) },
        el("h3", { class: "list-header__title list-header__title--mono" }, file ? (slash >= 0 ? file.slice(slash + 1) : file) : "파일을 특정하지 못한 지적"),
        el("div", { class: "list-header__right" },
          st ? el("span", { class: `badge badge--small badge--weak badge--${st[1]}` }, st[0]) : (file ? el("span", { class: "badge badge--small badge--weak badge--elephant" }, "변경 안 됨") : null),
          el("span", { class: "badge badge--medium badge--weak badge--elephant" }, `${items.length}건`),
          el("span", { class: "list-header__chevron", "aria-hidden": "true" })));
      const list = el("div", { class: "file-group__items" });
      items.sort((a, b) => a.rank - b.rank).forEach((x) => list.append(findingEl(x.raw, ctxFor, { sev: x.g })));
      const grp = el("div", { class: "finding-group file-group", "data-file": file },
        head, file && slash >= 0 ? el("div", { class: "list-header__desc" }, file.slice(0, slash)) : null, list);
      const fold = (on) => {
        if (on) state.folded.add(file); else state.folded.delete(file);
        grp.classList.toggle("is-folded", on);
        head.setAttribute("aria-expanded", String(!on));
        syncFoldAll();
      };
      grp.classList.toggle("is-folded", folded);
      head.addEventListener("click", () => fold(!state.folded.has(file)));
      head.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fold(!state.folded.has(file)); } });
      body.append(grp);
    }
    const clean = (ctx.files || []).filter((e) => !byFile.has(e.path));
    if (clean.length) {
      const names = clean.slice(0, 6).map((e) => e.path.slice(e.path.lastIndexOf("/") + 1)).join(", ") + (clean.length > 6 ? " 외" : "");
      body.append(el("p", { class: "empty" }, `지적이 없는 변경 파일 ${clean.length}개: ${names}`));
    }
  };
  // 파일별 보기에서만 쓰는 "모두 접기 / 모두 펼치기" 줄
  const foldAll = el("button", { type: "button", class: "text-button" });
  const foldBar = el("div", { class: "fold-bar", hidden: true }, foldAll);
  function syncFoldAll() {
    const files = [...body.querySelectorAll(".file-group")].map((g) => g.dataset.file);
    const allFolded = files.length > 0 && files.every((f) => state.folded.has(f));
    foldAll.textContent = allFolded ? "모두 펼치기" : "모두 접기";
    foldAll.dataset.mode = allFolded ? "open" : "close";
  }
  foldAll.addEventListener("click", () => {
    const files = [...body.querySelectorAll(".file-group")].map((g) => g.dataset.file);
    if (foldAll.dataset.mode === "open") state.folded.clear(); else files.forEach((f) => state.folded.add(f));
    draw();
  });
  const draw = () => {
    body.replaceChildren();
    if (state.view === "file") drawFiles(); else drawGrade();
    foldBar.hidden = state.view !== "file";
    if (state.view === "file") syncFoldAll();
    applyFilters();
    if (ctx.onDrawn) ctx.onDrawn(body);
  };
  const perspCount = {};
  for (const g of GROUPS) for (const md of r.groups[g.key]) { const p = splitTags(md).persp; if (p) perspCount[p] = (perspCount[p] || 0) + 1; }
  const present = PERSPECTIVES.filter((x) => perspCount[x]);
  const tools = el("div", { class: "findings-tools" });
  if (total && paths.length) {
    tools.append(tabs([{ value: "grade", label: "등급별" }, { value: "file", label: "파일별" }], "보는 방식", (v) => { state.view = v; draw(); }));
  }
  const filters = el("div", { class: "findings-filters" });
  if (present.length > 1) {
    const items = [{ value: "", label: `전체 ${total}` }, ...present.map((x) => ({ value: x, label: `${x} ${perspCount[x]}` }))];
    filters.append(segmented(items, "관점별로 보기", (v) => { state.persp = v; applyFilters(); }));
  }
  if (checks && total) {
    const only = el("input", { type: "checkbox" });
    only.addEventListener("change", () => { state.open = only.checked; applyFilters(); });
    filters.append(el("label", { class: "check-line" },
      el("span", { class: "check-box" }, only, el("span", { class: "check-box__mark", "aria-hidden": "true" })), el("span", {}, "처리 안 한 것만 보기")));
  }
  if (filters.children.length) tools.append(filters);
  tools.append(foldBar);
  if (tools.children.length) findings.append(tools);
  findings.append(body);
  updateCount();
  draw();
  main.append(findings);
  if (r.notes) {
    main.append(el("section", { class: "card review-card review-card--notes", "aria-label": "참고·한계" },
      el("div", { class: "list-header" }, el("h2", { class: "list-header__title" }, "참고·한계")),
      el("div", { class: "md", html: mdToHtml(r.notes) })));
  }
  // 결론(승인 / 변경 요청)
  const v = r.verdict && VERDICT[r.verdict];
  side.append(el("section", { class: "card review-card review-card--verdict", "aria-label": "결론" },
    el("div", { class: "list-header" }, el("h2", { class: "list-header__title" }, "결론"),
      v ? el("span", { class: `badge badge--large badge--fill badge--${v.color}` }, v.label) : null),
    r.conclusion ? el("div", { class: "md", html: mdToHtml(r.conclusion) }) : el("p", { class: "empty" }, "응답에 이 항목이 없어요.")));
  container.append(main, side);
}

/** answer 를 렌더링해 container 를 채운다. 새 형식(요약·발견 사항·결론)이면 그 모양으로, 아니면 옛 4섹션으로. */
export function renderAnswer(container, answer, ctx = {}) {
  container.replaceChildren();
  container.className = "answer-grid";
  if (!answer || !answer.trim()) {
    container.append(el("p", { class: "empty" }, "서버가 빈 answer 를 돌려줬어요."));
    return;
  }
  const review = parseReview(answer);
  if (review) { renderReviewV2(container, review, ctx); return; }
  const { preamble, sections } = splitSections(answer);
  const block = (title, body, present = true) => {
    const html = body ? mdToHtml(body) : "";
    const sev = countSeverity(html);
    const wrap = el("section", { class: "card", "aria-label": title },
      el("div", { class: "list-header" }, el("h2", { class: "list-header__title" }, title), el("div", { class: "list-header__right", html: sevSummary(sev) })),
      body ? el("div", { class: "md", html }) : el("p", { class: "empty" }, present ? "해당 없음" : "응답에 이 항목이 없어요."));
    return wrap;
  };
  if (preamble) {
    container.append(el("div", { class: "notice span-all" }, el("span", { class: "badge badge--small badge--weak badge--elephant" }, "안내"), el("div", { class: "md", style: "padding:0", html: mdToHtml(preamble) })));
  }
  if (!Object.keys(sections).length) { // 제목을 못 찾으면 통째로 한 블록
    container.append(block("리뷰 결과", answer));
    return;
  }
  SECTIONS.forEach((s) => {
    container.append(block(s.title, sections[s.key], s.key in sections));
  });
}

/** contexts 를 접이식 행(접이식)로 만든다. */
export function renderContexts(container, contexts) {
  container.replaceChildren();
  const d = el("details", { class: "board-row" }, el("summary", {}, `근거 자료 (${contexts.length})`));
  const body = el("div", { class: "board-row__body" });
  if (!contexts.length) body.append(el("p", { class: "empty", style: "padding:0" }, "비어 있어요."));
  for (const c of contexts) {
    body.append(el("div", {}, el("div", { class: "kv" }, el("span", { class: "board-row__id" }, String(c && c.doc_id != null ? c.doc_id : "(doc_id 없음)"))),
      el("pre", {}, String(c && c.text != null ? c.text : ""))));
  }
  d.append(body);
  container.append(d);
}

/** trace 를 접이식 행(접이식)로 만든다. */
export function renderTrace(container, trace) {
  container.replaceChildren();
  const d = el("details", { class: "board-row" }, el("summary", {}, `분석 과정 (${trace.length}단계)`));
  const body = el("div", { class: "board-row__body" });
  if (!trace.length) body.append(el("p", { class: "empty", style: "padding:0" }, "비어 있어요."));
  trace.forEach((t, i) => {
    body.append(el("details", { class: "board-row board-row--sub", style: "margin:0" }, el("summary", {}, `${i + 1}. ${t && t.step != null ? t.step : "(step 없음)"}`),
      el("div", { class: "board-row__body" },
        el("div", { class: "kv" }, "input"), el("pre", {}, String(t && t.input != null ? t.input : "")),
        el("div", { class: "kv" }, "output"), el("pre", {}, String(t && t.output != null ? t.output : "")))));
  });
  d.append(body);
  container.append(d);
}
