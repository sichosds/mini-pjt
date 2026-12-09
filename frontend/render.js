// 결과 렌더링. answer 는 마크다운 텍스트이므로 항상 HTML 이스케이프한 뒤 제한된 문법만 변환한다
// (제목·목록·표·코드 블록·굵게·인라인 코드). 서버가 보낸 문자열을 innerHTML 로 그대로 넣지 않는다.

/** HTML 이스케이프. */
export function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

// 심각도 → TDS Badge 색: 상=red, 중=yellow, 하=blue (small · weak)
const SEV_COLOR = { "상": "red", "중": "yellow", "하": "blue" };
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
      out.push(`<li${depth ? ` class="d${depth}"` : ""}>${inline(esc(li[3]))}</li>`);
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

// ───────────────────────── DOM 조립 (TDS ListHeader · Border · BoardRow) ─────────────────────────
function el(tag, attrs = {}, ...kids) {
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
const PERSPECTIVES = ["정확성", "유지보수성", "가독성", "효율성", "보안", "엣지 케이스·오류 처리"];
const TYPES = ["영향 범위", "누락 의심", "규칙 위반"];
const norm = (x) => x.replace(/\s+/g, "").replace(/[·ㆍ・,/]/g, "");
function splitTags(md) {
  const nl = md.indexOf("\n");
  const first = nl < 0 ? md : md.slice(0, nl), rest = nl < 0 ? "" : md.slice(nl);
  const m = first.match(/\s*`([^`·]+?)\s*[·ㆍ・]\s*([^`]+?)`\s*$/);
  if (!m) return { persp: "", type: "", md };
  const persp = PERSPECTIVES.find((x) => norm(x) === norm(m[1])) || "";
  const type = TYPES.find((x) => norm(x) === norm(m[2])) || "";
  if (!persp && !type) return { persp: "", type: "", md };
  return { persp, type, md: first.slice(0, m.index) + rest };
}

const GROUPS = [
  { key: "critical", title: "치명적", color: "red", desc: "버그 · 보안 문제 · breaking change" },
  { key: "improve", title: "개선사항", color: "yellow", desc: "코드 품질 · 성능 향상 제안" },
  { key: "minor", title: "사소한 사항", color: "blue", desc: "포맷팅 · 경미한 스타일 문제" },
];
const VERDICT = { approve: { label: "승인", color: "green" }, request: { label: "변경 요청", color: "red" } };

/** 결과 페이지 상단 요약: {format, verdict, counts} (새 형식) 또는 {format:"v1", sev} (옛 4섹션 형식). */
export function reviewOverview(answer) {
  const r = parseReview(answer);
  return r ? { format: "v2", verdict: r.verdict, counts: r.counts } : { format: "v1", sev: severityCounts(answer) };
}

/** reviewOverview 결과를 TDS Badge HTML 로 만든다. */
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

// 항목 본문의 "라벨: 값" 줄은 TDS TableRow(왼쪽 라벨 · 오른쪽 내용)로, 그 밖의 줄은 본문으로 보여 준다.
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

/** 발견 항목 한 건(ListRow 모양의 제목 + TableRow 줄들). */
function findingEl(raw) {
  const t = splitTags(raw);
  const s = splitFinding(t.md);
  const f = el("div", { class: "finding", "data-persp": t.persp, "data-type": t.type });
  if (t.persp || t.type) {
    f.append(el("div", { class: "finding__tags" },
      t.persp ? el("span", { class: "badge badge--small badge--weak badge--teal" }, t.persp) : null,
      t.type ? el("span", { class: "badge badge--small badge--weak badge--elephant" }, t.type) : null));
  }
  f.append(el("div", { class: "finding__title" + (s.bold ? "" : " finding__title--plain"), html: inlineHtml(s.title) }));
  for (const r of s.rows) {
    f.append(el("div", { class: "table-row" },
      el("div", { class: "table-row__left" }, r.label),
      el("div", { class: "table-row__right", html: inlineHtml(r.value).replace(/\n/g, "<br>") })));
  }
  if (s.extra) f.append(el("div", { class: "md", html: mdToHtml(s.extra) }));
  return f;
}

/** TDS SegmentedControl(size small, alignment fluid): role=radiogroup/radio, 흰 썸이 선택 항목으로 미끄러진다. */
function segmented(items, label, onChange) {
  const root = el("div", { class: "seg", role: "radiogroup", "aria-label": label });
  const thumb = el("div", { class: "seg__thumb", "aria-hidden": "true" });
  root.append(thumb);
  const btns = items.map((it, i) => {
    const b = el("button", { type: "button", class: "seg__item", role: "radio", "data-value": it.value, "aria-checked": String(i === 0), tabindex: i === 0 ? "0" : "-1" }, it.label);
    root.append(b);
    return b;
  });
  const place = () => {
    const b = btns.find((x) => x.getAttribute("aria-checked") === "true");
    if (!b || !b.offsetWidth) return;
    thumb.style.width = b.offsetWidth + "px";
    thumb.style.transform = `translateX(${b.offsetLeft}px)`;
    thumb.style.opacity = "1";
  };
  const select = (i, focus) => {
    btns.forEach((b, j) => { b.setAttribute("aria-checked", String(i === j)); b.tabIndex = i === j ? 0 : -1; });
    place();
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
  if (typeof ResizeObserver === "function") new ResizeObserver(place).observe(root);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(place);
  return root;
}

/** 관점별 필터(전체 + 응답에 나온 관점). 고른 관점이 아닌 항목은 숨기고, 비는 등급 묶음도 숨긴다. */
function filterBar(root, perspectives, counts, total) {
  const apply = (value) => {
    root.querySelectorAll(".finding").forEach((f) => { f.hidden = !!value && f.dataset.persp !== value; });
    root.querySelectorAll(".finding-group").forEach((g) => { g.hidden = !!value && !g.querySelector(".finding:not([hidden])"); });
  };
  const items = [{ value: "", label: `전체 ${total}` }, ...perspectives.map((x) => ({ value: x, label: `${x} ${counts[x]}` }))];
  return el("div", { class: "seg-wrap" }, segmented(items, "관점별로 보기", apply));
}

function renderReviewV2(container, r) {
  container.className = "review-v2";
  const main = el("div", { class: "review-v2__main" });
  const side = el("aside", { class: "review-v2__side", "aria-label": "결론" });
  if (r.preamble) {
    main.append(el("div", { class: "notice" }, el("span", { class: "badge badge--small badge--weak badge--yellow" }, "안내"), el("div", { class: "md", style: "padding:0", html: mdToHtml(r.preamble) })));
  }
  // 요약
  main.append(el("section", { class: "card", "aria-label": "요약" },
    el("div", { class: "list-header" }, el("h3", { class: "list-header__title" }, "요약")),
    r.summary ? el("div", { class: "md", html: mdToHtml(r.summary) }) : el("p", { class: "empty" }, r.hasSummary ? "해당 없음" : "응답에 이 항목이 없어요.")));
  // 발견 사항 — 치명적 / 개선사항 / 사소한 사항 (ListHeader 로 나누고, 묶음 사이는 Border height16)
  const total = GROUPS.reduce((n, g) => n + r.counts[g.key], 0);
  const findings = el("section", { class: "card", "aria-label": "발견 사항" },
    el("div", { class: "list-header" },
      el("h3", { class: "list-header__title" }, "발견 사항"),
      el("div", { class: "list-header__right" }, `총 ${total}건`)));
  if (r.intro) findings.append(el("div", { class: "md", html: mdToHtml(r.intro) }));
  const perspCount = {};
  for (const g of GROUPS) for (const md of r.groups[g.key]) { const p = splitTags(md).persp; if (p) perspCount[p] = (perspCount[p] || 0) + 1; }
  const present = PERSPECTIVES.filter((x) => perspCount[x]);
  if (present.length > 1) findings.append(filterBar(findings, present, perspCount, total));
  for (const g of GROUPS) {
    const items = r.groups[g.key];
    const grp = el("div", { class: `finding-group finding-group--${g.key}` },
      el("div", { class: "list-header" },
        el("h4", { class: "list-header__title" }, g.title),
        el("div", { class: "list-header__right" }, el("span", { class: `badge badge--medium badge--weak badge--${g.color}` }, `${items.length}건`))),
      el("div", { class: "list-header__desc" }, g.desc));
    if (items.length) items.forEach((raw) => grp.append(findingEl(raw)));
    else grp.append(el("p", { class: "empty" }, "해당 사항 없음"));
    findings.append(grp);
  }
  main.append(findings);
  if (r.notes) {
    main.append(el("section", { class: "card", "aria-label": "참고·한계" },
      el("div", { class: "list-header" }, el("h3", { class: "list-header__title" }, "참고·한계")),
      el("div", { class: "md", html: mdToHtml(r.notes) })));
  }
  // 결론(승인 / 변경 요청)
  const v = r.verdict && VERDICT[r.verdict];
  side.append(el("section", { class: "card", "aria-label": "결론" },
    el("div", { class: "list-header" }, el("h3", { class: "list-header__title" }, "결론"),
      v ? el("span", { class: `badge badge--large badge--fill badge--${v.color}` }, v.label) : null),
    r.conclusion ? el("div", { class: "md", html: mdToHtml(r.conclusion) }) : el("p", { class: "empty" }, "응답에 이 항목이 없어요.")));
  container.append(main, side);
}

/** answer 를 렌더링해 container 를 채운다. 새 형식(요약·발견 사항·결론)이면 그 모양으로, 아니면 옛 4섹션으로. */
export function renderAnswer(container, answer) {
  container.replaceChildren();
  container.className = "answer-grid";
  if (!answer || !answer.trim()) {
    container.append(el("p", { class: "empty" }, "서버가 빈 answer 를 돌려줬어요."));
    return;
  }
  const review = parseReview(answer);
  if (review) { renderReviewV2(container, review); return; }
  const { preamble, sections } = splitSections(answer);
  const block = (title, body, present = true) => {
    const html = body ? mdToHtml(body) : "";
    const sev = countSeverity(html);
    const wrap = el("section", { class: "card", "aria-label": title },
      el("div", { class: "list-header" }, el("h3", { class: "list-header__title" }, title), el("div", { class: "list-header__right", html: sevSummary(sev) })),
      body ? el("div", { class: "md", html }) : el("p", { class: "empty" }, present ? "해당 없음" : "응답에 이 항목이 없어요."));
    return wrap;
  };
  if (preamble) {
    container.append(el("div", { class: "notice span-all" }, el("span", { class: "badge badge--small badge--weak badge--yellow" }, "안내"), el("div", { class: "md", style: "padding:0", html: mdToHtml(preamble) })));
  }
  if (!Object.keys(sections).length) { // 제목을 못 찾으면 통째로 한 블록
    container.append(block("리뷰 결과", answer));
    return;
  }
  SECTIONS.forEach((s) => {
    container.append(block(s.title, sections[s.key], s.key in sections));
  });
}

/** contexts 를 BoardRow(접이식)로 만든다. */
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

/** trace 를 BoardRow(접이식)로 만든다. */
export function renderTrace(container, trace) {
  container.replaceChildren();
  const d = el("details", { class: "board-row" }, el("summary", {}, `실행 흔적 (${trace.length}단계)`));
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
