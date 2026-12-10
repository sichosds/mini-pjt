// 리뷰 내보내기: 복사·내려받기, 그리고 PR 템플릿(pr_template.md)에 맞춘 PR 메시지 만들기.
// 서버를 다시 부르지 않고 화면이 가진 리뷰 결과(answer)·변경 파일·"고쳤어요" 표시로 만든다.
import { parseReview, splitTags, GROUPS, mdToHtml, segmented, el } from "./render.js";
import { findingKey, findingTitle, primaryFile, isDone } from "./findings.js";
import { openSheet } from "./sheet.js";
import { button, showToast } from "./ui.js";

// ───────────────────────── 복사 · 저장 ─────────────────────────
/** 클립보드에 복사한다. 사내 http(보안 컨텍스트 아님)에서는 clipboard API 가 막혀 있어 textarea 방식으로 대신한다. */
export async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; }
  } catch { /* 아래 방식으로 */ }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;top:0;left:0;opacity:0;pointer-events:none";
  document.body.append(ta);
  const prev = document.activeElement;
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  if (prev && prev.focus) prev.focus({ preventScroll: true });
  return ok;
}

/** 텍스트를 파일로 내려받는다. */
export function downloadText(filename, text, mime = "text/markdown;charset=utf-8") {
  const url = URL.createObjectURL(new Blob(["﻿" + text], { type: mime }));
  const a = document.createElement("a");
  a.href = url; a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** 복사하고 결과를 알려 준다. */
export async function copyWithToast(text, what) {
  const ok = await copyText(text);
  showToast(ok ? `${what} 복사했어요` : "복사하지 못했어요. 직접 선택해서 복사해 주세요");
  return ok;
}

const pad = (n) => String(n).padStart(2, "0");
const stamp = (d = new Date()) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
const fileStamp = (d = new Date()) => `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}`;

function metaLines(session, sentCount) {
  const out = [];
  if (session.repoUrl) out.push(`- 저장소: ${session.repoUrl}`);
  if (session.headSha) out.push(`- 기준 커밋: \`${session.headSha.slice(0, 7)}\`${session.branch ? ` (브랜치 ${session.branch})` : ""}`);
  out.push(`- 리뷰한 변경 파일: ${sentCount}개`);
  return out;
}

/** 리뷰 전체를 마크다운 문서로(복사·저장용). */
export function reviewMarkdown({ answer, session, sentCount }) {
  const head = ["# 코드 리뷰 결과", "", `- 리뷰 일시: ${stamp()}`, ...metaLines(session, sentCount), ""].join("\n");
  return head + "\n" + String(answer).trim() + "\n";
}

export const reviewFileName = (ext = "md") => `code-review-${fileStamp()}.${ext}`;

// ───────────────────────── PR 메시지 ─────────────────────────
const STATUS_TEXT = { added: "추가", modified: "수정", deleted: "삭제" };
const SEV_TEXT = { critical: "치명적", improve: "개선사항", minor: "사소한 사항" };
const stripMd = (t) => String(t).replace(/\*\*|`/g, "").replace(/\s+/g, " ").trim();

/** 문장 단위로 나눈다(마침표 뒤 공백 기준; `a.py` 처럼 공백이 없는 마침표는 나누지 않는다). */
function sentences(text) { return String(text).split(/(?<=[.!?。])\s+/).map((x) => x.trim()).filter(Boolean); }

/** 리뷰 요약을 "무엇을 바꿨나"(그러나·하지만 앞)와 "리뷰가 지적한 점"(그 뒤)으로 가른다. */
function splitSummary(summary) {
  const all = sentences(summary);
  const i = all.findIndex((s, idx) => idx > 0 && /^(그러나|하지만|다만|그런데|반면|그렇지만)/.test(s));
  return i < 0 ? { change: all.join(" "), concern: "" } : { change: all.slice(0, i).join(" "), concern: all.slice(i).join(" ") };
}

function makeTitle(change, branch) {
  const first = sentences(change)[0] || "";
  let t = stripMd(first.replace(/^이번\s*(변경|수정|PR|작업)(은|에서는|에서|이)?\s*/, "")).replace(/[.。]$/, "");
  if (!t) t = branch ? `${branch} 변경` : "변경 내용 정리";
  return t.length > 72 ? t.slice(0, 71).trimEnd() + "…" : t;
}

/** PR 메시지에 들어갈 항목별 값을 만든다. 값이 없으면 "해당 없음". */
export function buildPrParts({ answer, session, sentPaths, checks = new Map() }) {
  const entries = (session.entries || []).filter((e) => !sentPaths || sentPaths.includes(e.path));
  const paths = entries.map((e) => e.path);
  const r = parseReview(answer);
  const none = "- 해당 없음";

  const { change, concern } = splitSummary(r ? r.summary : String(answer).split("\n\n")[0] || "");
  const files = entries.length
    ? ["| 상태 | 파일 | 줄 |", "|---|---|---|", ...entries.slice(0, 30).map((e) => `| ${STATUS_TEXT[e.status] || e.status} | \`${e.path}\` | ${e.binary ? "바이너리" : `+${e.added} −${e.removed}`} |`),
      ...(entries.length > 30 ? [`| … | 외 ${entries.length - 30}개 | |`] : [])].join("\n")
    : none;

  const all = [];
  if (r) GROUPS.forEach((g) => r.groups[g.key].forEach((raw) => all.push({ g, raw, key: findingKey(raw), title: findingTitle(raw), file: primaryFile(raw, paths), type: splitTags(raw).type })));
  const line = (x, done) => `- [${done ? "x" : " "}] **${x.title}**${x.file ? ` — \`${x.file}\`` : ""} (${SEV_TEXT[x.g.key]}${checks.get(x.key) === "later" ? " · 나중에 볼게요" : ""})`;
  const open = all.filter((x) => !isDone(checks.get(x.key)));
  const done = all.filter((x) => checks.get(x.key) === "fixed");
  const falsePos = all.filter((x) => checks.get(x.key) === "fp");
  const impactItems = open.filter((x) => x.type === "영향 범위" || x.type === "누락 의심");

  const status = [];
  if (r) {
    status.push(`- 결론: ${r.verdict === "approve" ? "승인" : r.verdict === "request" ? "변경 요청" : "확인 필요"}`);
    status.push(`- 지적: 치명적 ${r.counts.critical} · 개선사항 ${r.counts.improve} · 사소한 사항 ${r.counts.minor}${all.length ? ` (처리 ${done.length + falsePos.length}/${all.length}${falsePos.length ? ` · 오탐 ${falsePos.length}` : ""})` : ""}`);
    if (concern) status.push(`- 리뷰 요약: ${concern}`);
  } else status.push("- 구조화된 리뷰 결과가 없어 요약만 담았어요.");

  return {
    title: makeTitle(change, session.branch),
    values: {
      summary: change || "(리뷰 요약에서 변경 내용을 찾지 못했어요. 직접 적어 주세요.)",
      files,
      impact: impactItems.length ? impactItems.map((x) => line(x, false)).join("\n").replace(/- \[ \] /g, "- ") : none,
      review_status: status.join("\n"),
      findings_open: open.length ? open.map((x) => line(x, false)).join("\n") : "- 남은 지적이 없어요",
      findings_done: done.length ? done.map((x) => line(x, true)).join("\n") : "- 아직 없어요",
      findings_fp: falsePos.length ? falsePos.map((x) => line(x, true)).join("\n") : "- 없어요",
      meta: [...metaLines(session, entries.length), "- 이 설명은 AI 사전 리뷰 결과로 만든 초안이에요. 올리기 전에 직접 읽고 고쳐 주세요."].join("\n"),
    },
  };
}

/** 템플릿의 {{자리}} 를 채우고 주석을 지운다. 알 수 없는 자리는 그대로 둔다. */
export function fillTemplate(template, values) {
  return String(template).replace(/<!--[\s\S]*?-->\s*/g, "").replace(/\{\{(\w+)\}\}/g, (m, k) => (k in values ? values[k] : m)).replace(/\n{3,}/g, "\n\n").trim() + "\n";
}

async function loadTemplate() {
  const res = await fetch("pr_template.md", { cache: "no-store" });
  if (!res.ok) throw new Error("템플릿(pr_template.md)을 불러오지 못했어요.");
  return res.text();
}

/** PR 메시지 창을 연다. 제목·본문을 고칠 수 있고, 미리보기와 복사·저장을 제공한다. */
export async function openPrSheet({ answer, session, sentPaths, checks }) {
  let template;
  try { template = await loadTemplate(); } catch (e) { showToast(e.message); return; }
  const make = () => { const p = buildPrParts({ answer, session, sentPaths, checks }); return { title: p.title, body: fillTemplate(template, p.values) }; };
  let cur = make();

  const titleIn = el("input", { class: "field__input pr__title", type: "text", "aria-label": "PR 제목", spellcheck: "false" });
  titleIn.value = cur.title;
  const preview = el("div", { class: "md pr__preview" });
  const area = el("textarea", { class: "pr__area", "aria-label": "PR 본문(마크다운)", spellcheck: "false", rows: "18" });
  area.value = cur.body;
  area.hidden = true;
  const render = () => { preview.innerHTML = mdToHtml(area.value); };
  render();
  const tabs = segmented([{ value: "preview", label: "미리보기" }, { value: "edit", label: "마크다운 편집" }], "보기 방식", (v) => {
    if (v === "edit") { preview.hidden = true; area.hidden = false; area.focus(); } else { render(); area.hidden = true; preview.hidden = false; }
  });
  const content = el("div", { class: "pr" },
    el("p", { class: "pr__note" }, "리뷰 결과로 만든 초안이에요. 템플릿은 pr_template.md 이고, 제목과 본문은 여기서 고칠 수 있어요."),
    el("label", { class: "field__label", for: "pr-title" }, "제목"),
    el("span", { class: "field__box" }, titleIn),
    el("div", { class: "seg-wrap pr__tabs" }, tabs),
    preview, area);
  titleIn.id = "pr-title";

  const full = () => `${titleIn.value.trim()}\n\n${area.value.trim()}\n`;
  const footer = [
    button({ label: "다시 만들기", variant: "weak", color: "dark", size: "medium", onClick: () => { cur = make(); titleIn.value = cur.title; area.value = cur.body; render(); showToast("처음 초안으로 되돌렸어요"); } }),
    button({ label: "제목 복사", variant: "weak", color: "dark", size: "medium", onClick: () => copyWithToast(titleIn.value.trim(), "제목을") }),
    button({ label: "본문 복사", variant: "weak", color: "dark", size: "medium", onClick: () => copyWithToast(area.value.trim() + "\n", "본문을") }),
    button({ label: "Markdown 저장", variant: "weak", color: "dark", size: "medium", onClick: () => downloadText(reviewFileName("md").replace("code-review", "pr-message"), full()) }),
    button({ label: "전체 복사", size: "medium", onClick: () => copyWithToast(full(), "PR 메시지를") }),
  ];
  openSheet({ title: "PR 메시지", subtitle: "제목 + 본문", content, footer });
}
