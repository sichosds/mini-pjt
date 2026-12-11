"""RAG 파이프라인: `data/*.md` 를 규칙 ID 단위로 청킹해 Chroma 에 넣고, BM25(Kiwi)와 합친 하이브리드 검색기를 만든다.

문서 ID 규칙: `doc_id = <파일명>#<규칙ID>` (예: `coding_rules_sql.md#CR-SQL-001`).
실행: `python -m src.retriever --query "SQL 문자열 연결" [--rebuild]`
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from langchain_core.documents import Document

from src.core.settings import COLLECTION_NAME, Settings, get_settings

logger = logging.getLogger(__name__)

_RULE_HEADING = re.compile(r"^((?:CR|FD)-[A-Z]{2,3}-\d{3})\s+(.*)$")
_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:-[A-Za-z0-9]+)*")
_KEEP_TAGS = {"NNG", "NNP", "NNB", "NR", "NP", "VV", "VA", "SL", "SN"}
DEFAULT_RULE_PREFIXES = ("coding_rules_", "api_conventions")  # 이 접두사로 시작하면 kind=rule, 아니면 feature(설정으로 바꾼다)
DEFAULT_EMBED_SIGNATURE = ("bedrock", "amazon.titan-embed-text-v2:0", "")  # 이 조합은 예전 컬렉션 이름을 그대로 쓴다


# ── 청킹 ────────────────────────────────────────────────────────


_FENCE = re.compile(r"^\s*(```|~~~)")
_FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
_WIKILINK = re.compile(r"(?<!!)\[\[([^\[\]|#]+)(?:#[^\[\]|]*)?(?:\|([^\[\]]*))?\]\]")
_WIKI_EMBED = re.compile(r"!\[\[[^\]]*\]\]")
_SPECULATION = re.compile(r"^\s*>\s*\[!추측\][-+]?\s*")  # 위키 키트(wiki_kit)의 추측 표기. 바로 다음의 `>` 줄들도 같은 추측이다
SPECULATION_LABEL = "[미확인 추측 — 근거로 단정하지 말 것]"
STALE_NOTE = "[주의] 코드가 바뀐 뒤 다시 확인되지 않은 문서(stale)입니다. 이 내용만으로 단정하지 말고 코드로 확인하세요."


def apply_speculation(text: str, mode: str = "mark") -> tuple[str, int]:
    """위키의 `> [!추측] …` 표기(이어지는 `>` 줄 포함)를 적재 방식에 맞게 바꾼다. (바꾼 글, 추측 건수).

    mark: 한 줄 `[미확인 추측 — …] 내용` 으로 바꾼다(검색되지만 리뷰가 사실로 단정하지 않게) / drop: 지운다 / keep: 그대로.
    코드 블록 안은 건드리지 않는다.
    """
    lines = text.split("\n")
    out: list[str] = []
    count = 0
    in_fence = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if _FENCE.match(line):
            in_fence = not in_fence
        m = None if in_fence else _SPECULATION.match(line)
        if not m:
            out.append(line)
            i += 1
            continue
        count += 1
        parts = [line[m.end():].strip()]
        i += 1
        while i < len(lines) and lines[i].lstrip().startswith(">") and not _SPECULATION.match(lines[i]):
            parts.append(re.sub(r"^\s*>\s?", "", lines[i]).strip())
            i += 1
        if mode == "keep":
            out.extend(lines[i - len(parts):i])
        elif mode == "mark":
            out.append(f"{SPECULATION_LABEL} " + " ".join(p for p in parts if p))
    return "\n".join(out), count


def iter_knowledge_files(root: Path, s: Settings | None = None) -> tuple[list[Path], int]:
    """지식 폴더의 `.md` 목록(제외 규칙 적용)과 제외한 파일 수를 돌려준다.

    `KNOWLEDGE_RECURSIVE` 면 하위 폴더까지 읽고, `KNOWLEDGE_EXCLUDE_FILES`(index.md·log.md 등)와
    `KNOWLEDGE_EXCLUDE_DIRS`(raw·assets·.obsidian 등) 는 지식이 아니므로 건너뛴다.
    """
    s = s or get_settings()
    ex_files = {x.lower() for x in s.knowledge_exclude_files}
    ex_dirs = {x.lower() for x in s.knowledge_exclude_dirs}
    keep: list[Path] = []
    skipped = 0
    for md in sorted(root.glob("**/*.md" if s.knowledge_recursive else "*.md")):
        rel = md.relative_to(root)
        if md.name.lower() in ex_files or any(part.lower() in ex_dirs for part in rel.parts[:-1]):
            skipped += 1
            continue
        keep.append(md)
    return keep, skipped


def _split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """문서 맨 위 `---` 블록(YAML frontmatter)을 떼어 `{키: 값}` 과 본문으로 나눈다. 목록 값은 쉼표로 이어 붙인다."""
    m = _FRONT.match(text)
    if not m:
        return {}, text
    meta: dict[str, str] = {}
    cur = ""
    for line in m.group(1).splitlines():
        kv = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if kv:
            cur = kv.group(1).lower()
            meta[cur] = kv.group(2).strip().strip("[]").strip()
        elif cur and (li := re.match(r"^\s*-\s+(.*)$", line)):
            meta[cur] = (meta[cur] + ", " if meta[cur] else "") + li.group(1).strip()
    return {k: v.strip("'\" ") for k, v in meta.items()}, text[m.end():]


def _outline(text: str, level: int) -> tuple[str, list[tuple[str, str]]]:
    """`level` 단계 제목(`##` 이면 2)으로 나눠 (첫 제목 앞 글, [(제목, 본문)])을 돌려준다. 코드 블록 안의 `#` 는 제목이 아니다."""
    head_re = re.compile(r"^#{%d}\s+(.+?)\s*$" % level)
    intro: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        m = None if in_fence else head_re.match(line)
        if m:
            sections.append((m.group(1), []))
        else:
            (sections[-1][1] if sections else intro).append(line)
    return "\n".join(intro), [(h, "\n".join(b)) for h, b in sections]


def heading_lines(text: str) -> list[tuple[int, int, str]]:
    """문서의 제목 줄을 [(줄 번호(0부터), 단계(`#` 개수), 제목 글)] 로 돌려준다. frontmatter·코드 블록 안의 `#` 는 제목이 아니다.

    `load_chunks` 와 같은 기준으로 제목을 찾으므로, 점검기·규칙 ID 부여기가 적재와 어긋나지 않는다.
    """
    lines = text.splitlines()
    m = _FRONT.match(text)
    start = text[: m.end()].count("\n") if m else 0
    out: list[tuple[int, int, str]] = []
    in_fence = False
    for i in range(start, len(lines)):
        line = lines[i]
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        h = None if in_fence else re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if h:
            out.append((i, len(h.group(1)), h.group(2)))
    return out


def _clean_wikilinks(text: str) -> tuple[str, list[str]]:
    """`[[문서|표시]]` 를 표시 글로, `[[문서]]` 를 문서 이름으로 바꾸고 연결된 문서 이름을 모은다. 코드 블록은 건드리지 않는다."""
    links: list[str] = []

    def sub(m: re.Match[str]) -> str:
        target = m.group(1).strip()
        if target and target not in links:
            links.append(target)
        return (m.group(2) or target).strip()

    out: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            out.append(line)
        elif in_fence:
            out.append(line)
        else:
            out.append(_WIKILINK.sub(sub, _WIKI_EMBED.sub("", line)))
    return "\n".join(out), links


def _pack(body: str, limit: int) -> list[str]:
    """긴 본문을 빈 줄(문단) 단위로 limit 글자 안팎으로 묶는다. 한 문단이 limit 보다 길면 줄 단위로 자른다."""
    parts: list[str] = []
    cur = ""
    for para in re.split(r"\n\s*\n", body):
        pieces = [para] if len(para) <= limit else [
            "\n".join(g) for g in _group_lines(para.splitlines(), limit)
        ]
        for piece in pieces:
            if cur and len(cur) + len(piece) + 2 > limit:
                parts.append(cur)
                cur = piece
            else:
                cur = f"{cur}\n\n{piece}" if cur else piece
    if cur.strip():
        parts.append(cur)
    return parts or [body]


def _group_lines(lines: list[str], limit: int) -> list[list[str]]:
    """줄을 limit 글자를 넘지 않게 묶는다(한 줄이 limit 보다 길면 그 줄만 따로 둔다)."""
    groups: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for ln in lines:
        if cur and size + len(ln) + 1 > limit:
            groups.append(cur)
            cur, size = [], 0
        cur.append(ln)
        size += len(ln) + 1
    if cur:
        groups.append(cur)
    return groups


def _split_long(head: str, body: str, limit: int) -> list[tuple[str, str]]:
    """본문이 limit 글자를 넘으면 `###` 소제목 단위로, 그래도 길면 문단 단위로 나눈다. 짧으면 그대로 [(제목, 본문)]."""
    if len(body) <= limit:
        return [(head, body)]
    lead, subs = _outline(body, 3)
    pieces = ([(head, lead)] if lead.strip() else []) + [(f"{head} / {h}", b) for h, b in subs]
    out: list[tuple[str, str]] = []
    for h, b in pieces or [(head, body)]:
        out.extend((h, part) for part in (_pack(b, limit) if len(b) > limit else [b]))
    return out


def load_chunks(data_dir: Path | str | None = None, rule_prefixes: tuple[str, ...] | None = None) -> list[Document]:
    """지식 폴더(`KNOWLEDGE_DIR`, 기본 `data/`)의 `*.md` 를 `## 제목` 단위로 나눠 Document 리스트로 만든다.

    - `## CR-SQL-001 제목` 처럼 규칙 ID 로 시작하는 제목은 ID 단위(`doc_id = 경로#규칙ID`), 그 밖의 문서는 제목 단위(`경로#제목`).
    - 하위 폴더도 읽고(`경로` 는 지식 폴더 기준 상대 경로), index.md·log.md 같은 비지식 파일은 건너뛴다(설정으로 바꾼다).
    - 문서 맨 위 frontmatter 는 떼어 내고 title·tags 만 조각에 반영한다. `[[위키 링크]]` 는 글자로 바꾸고 연결된 문서는 `관련:` 줄로 남긴다.
    - `##` 가 하나도 없는 문서는 통째로 한 조각(`경로#개요`)이다. 첫 `##` 앞 소개글은 `KNOWLEDGE_INCLUDE_INTRO` 일 때만 넣는다.
    - 한 조각이 `KNOWLEDGE_MAX_CHARS` 를 넘으면 `###`·문단 단위로 나눈다. 같은 제목이 겹치면 `제목 (2)` 로 구분한다.
    - 위키의 `> [!추측]` 줄은 `KNOWLEDGE_SPECULATION`(기본 mark: 미확인 표시), frontmatter `status: stale` 문서는
      `KNOWLEDGE_STALE`(기본 mark: 조각마다 재확인 전 표시, drop 이면 적재 안 함)에 따라 처리한다. 해당 조각 메타에
      `speculative`·`status` 를 남긴다(그 밖의 문서는 메타·내용이 그대로다).
    """
    s = get_settings()
    root = Path(data_dir) if data_dir is not None else Path(s.knowledge_dir)
    prefixes = tuple(rule_prefixes) if rule_prefixes is not None else tuple(s.knowledge_rule_prefixes)
    limit = s.knowledge_max_chars
    docs: list[Document] = []
    seen: dict[str, int] = {}  # 같은 파일에 같은 제목이 또 나오면 id 가 겹쳐 적재가 깨지므로 (2), (3) 을 붙인다
    files, _ = iter_knowledge_files(root, s)
    for md in files:
        rel = md.relative_to(root).as_posix()
        try:
            raw = md.read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, OSError) as e:  # CP949 로 저장한 문서 하나가 RAG·리뷰 전체를 멈추지 않게 건너뛴다(점검 보고의 empty_files 에 나온다)
            logger.warning("지식 문서를 읽지 못해 건너뜁니다: %s (%s)", rel, type(e).__name__)
            continue
        meta, text = _split_frontmatter(raw)
        stale = meta.get("status", "").lower() == "stale"
        if stale and s.knowledge_stale == "drop":
            logger.info("stale 문서라 적재하지 않습니다(KNOWLEDGE_STALE=drop): %s", rel)
            continue
        text, _ = apply_speculation(text, s.knowledge_speculation)
        title_m = re.search(r"^#\s+(.+)$", text, re.M)
        title = meta.get("title") or (title_m.group(1).strip() if title_m else md.stem)
        tags = meta.get("tags", "")
        kind = "rule" if md.name.startswith(prefixes) else "feature"
        intro, sections = _outline(text, 2)
        intro_body = "\n".join(ln for ln in intro.splitlines() if not re.match(r"^#\s+", ln)).strip()
        # (키, 표시 제목, 본문, rule_id, 종류, 메타 title)
        entries: list[tuple[str, str, str, str, str, str]] = []
        if intro_body and (s.knowledge_include_intro or not sections):
            entries += [("개요", "개요", part, "", "page", title) for _, part in _split_long("개요", intro_body, limit)]
        for head, body in sections:
            head = head.strip()
            if not head or not body.strip():  # 제목만 있는 섹션(소제목을 `##` 로 승격한 뒤 남은 부모 등)은 근거가 없어 조각으로 만들지 않는다
                continue
            m = _RULE_HEADING.match(head)
            rule_id, rule_title = (m.group(1), m.group(2).strip()) if m else ("", head)
            label = f"{rule_id} {rule_title}" if m else head
            for sub_label, part in _split_long(label, body.strip(), limit):
                entries.append((rule_id if m else sub_label, sub_label, part, rule_id, "section", rule_title if m else sub_label))
        for key, label, body, rule_id, level, meta_title in entries:
            body, links = _clean_wikilinks(body)
            seen[f"{rel}#{key}"] = seen.get(f"{rel}#{key}", 0) + 1
            n = seen[f"{rel}#{key}"]
            doc_key = key if n == 1 else f"{key} ({n})"
            lines = [f"[{title}] {label}"]
            if tags:
                lines.append(f"태그: {tags}")
            if stale and s.knowledge_stale == "mark":
                lines.append(STALE_NOTE)
            lines.append(body.strip())
            if links:
                lines.append("관련: " + ", ".join(links))
            metadata: dict[str, Any] = {"doc_id": f"{rel}#{doc_key}", "rule_id": rule_id, "source": rel, "kind": kind,
                                        "title": meta_title, "level": level}
            if stale:  # 그 밖의 문서는 메타를 늘리지 않는다(기존 조각이 다시 임베딩되지 않게)
                metadata["status"] = "stale"
            if SPECULATION_LABEL in body or (s.knowledge_speculation == "keep" and any(_SPECULATION.match(x) for x in body.splitlines())):
                metadata["speculative"] = True
            docs.append(Document(page_content="\n".join(lines), metadata=metadata))
    return docs


def embed_signature(s: Settings) -> tuple[str, str, str]:
    """임베딩 모델을 가리키는 값(공급자, 모델, 엔드포인트). 이 값이 달라지면 벡터 차원·공간이 달라 컬렉션을 따로 쓴다."""
    return (s.embed_provider, s.embed_model_id, s.embed_endpoint_url)


def collection_name(s: Settings, base: str = COLLECTION_NAME) -> str:
    """컬렉션 이름. 기본 임베딩(Bedrock Titan v2)은 예전 이름 그대로, 다른 모델이면 모델 식별 해시를 붙인다."""
    sig = embed_signature(s)
    if sig == DEFAULT_EMBED_SIGNATURE:
        return base
    return f"{base}_{hashlib.sha1('|'.join(sig).encode('utf-8')).hexdigest()[:8]}"


def _fingerprint(docs: list[Document], signature: str = "") -> str:
    h = hashlib.sha256()
    h.update(signature.encode("utf-8"))
    for d in docs:
        h.update(d.metadata["doc_id"].encode("utf-8"))
        h.update(d.page_content.encode("utf-8"))
    return h.hexdigest()


# ── 토크나이저(BM25) ─────────────────────────────────────────────


@lru_cache(maxsize=1)
def _kiwi() -> Any:
    from kiwipiepy import Kiwi

    return Kiwi()


def tokenize(text: str) -> list[str]:
    """한국어 형태소 + 영문 식별자(함수명·규칙 ID)를 토큰으로 만든다.

    식별자는 통째와 `_`·`-` 로 쪼갠 조각을 모두 넣어 `calculate_leave_days`, `CR-SQL-001` 도 찾게 한다.
    """
    tokens: list[str] = []
    for ident in _IDENT.findall(text or ""):
        low = ident.lower()
        tokens.append(low)
        parts = [p for p in re.split(r"[_\-]", low) if p]
        if len(parts) > 1:
            tokens.extend(parts)
    tokens.extend(t.form.lower() for t in _kiwi().tokenize(text or "") if t.tag in _KEEP_TAGS)
    return tokens


# ── 벡터 저장소·검색기 ────────────────────────────────────────────


def build_vectorstore(
    embeddings: Any = None,
    chroma_dir: Path | str | None = None,
    collection: str | None = None,
    rebuild: bool = False,
    settings: Settings | None = None,
) -> Any:
    """Chroma 컬렉션을 만든다. 문서 내용이 바뀌었거나 `rebuild` 면 지우고 다시 적재한다(멱등).

    문서를 고치면 청크 지문이 달라져 자동으로 재적재된다. 임베딩 모델을 바꾸면 컬렉션 이름이 달라져
    새 컬렉션에 다시 적재한다(예전 컬렉션은 건드리지 않는다). 모델은 적재와 질의에서 같아야 한다.
    """
    from langchain_chroma import Chroma

    from src.core.llm import get_embeddings

    s = settings or get_settings()
    emb = embeddings or get_embeddings(s)
    chroma_dir = Path(chroma_dir) if chroma_dir is not None else Path(s.chroma_dir)
    collection = collection or collection_name(s)
    chroma_dir.mkdir(parents=True, exist_ok=True)
    docs = load_chunks(Path(s.knowledge_dir), s.knowledge_rule_prefixes)
    fp = _fingerprint(docs, "|".join(embed_signature(s)) if embed_signature(s) != DEFAULT_EMBED_SIGNATURE else "")
    marker = chroma_dir / f"{collection}.fingerprint"

    def open_store() -> Any:
        return Chroma(collection_name=collection, embedding_function=emb, persist_directory=str(chroma_dir))

    store = open_store()
    same = marker.exists() and marker.read_text(encoding="utf-8").strip() == fp
    if rebuild or not same or store._collection.count() != len({d.metadata["doc_id"] for d in docs}):
        store.delete_collection()
        store = open_store()
        store.add_documents(docs, ids=[d.metadata["doc_id"] for d in docs])
        marker.write_text(fp, encoding="utf-8")
    return store


def knowledge_report(data_dir: Path | str | None = None, rule_prefixes: tuple[str, ...] | None = None) -> dict[str, Any]:
    """지식 폴더 점검: 읽은 파일 수, 제외한 파일 수(index.md 등), 조각 수, 조각이 하나도 안 나온 파일(내용이 비었거나 UTF-8 이 아닌 문서), 번호를 붙여 구분한 제목."""
    s = get_settings()
    root = Path(data_dir) if data_dir is not None else Path(s.knowledge_dir)
    docs = load_chunks(root, rule_prefixes)
    paths, skipped = iter_knowledge_files(root, s)
    files = [p.relative_to(root).as_posix() for p in paths]
    with_chunks = {d.metadata["source"] for d in docs}
    return {
        "files": len(files),
        "skipped_files": skipped,
        "chunks": len(docs),
        "empty_files": [f for f in files if f not in with_chunks],
        "renumbered_titles": [d.metadata["doc_id"] for d in docs if re.search(r" \(\d+\)$", d.metadata["doc_id"])],
    }


def diff_chunks(old: dict[str, str], by_id: dict[str, Document]) -> tuple[list[str], list[str], list[str]]:
    """벡터DB 에 있는 조각(`{id: 본문}`)과 지금 문서의 조각을 비교해 (새로 생긴 id, 본문이 바뀐 id, 사라진 id)를 돌려준다."""
    added = [i for i in by_id if i not in old]
    changed = [i for i in by_id if i in old and old[i] != by_id[i].page_content]
    removed = [i for i in old if i not in by_id]
    return added, changed, removed


def preview_sync(settings: Settings | None = None, chroma_dir: Path | str | None = None, collection: str | None = None) -> dict[str, Any]:
    """`sync_knowledge` 를 돌리면 무엇이 바뀔지 **임베딩 호출 없이** 미리 센다(벡터DB 는 읽기만 하고 만들지도 않는다).

    반환: {"mode": full|incremental|unchanged, "added", "updated", "removed", "unchanged", "chunks"}.
    벡터DB·컬렉션이 아직 없으면 mode=full(전체 적재 예정)이다.
    """
    import chromadb

    s = settings or get_settings()
    chroma_dir = Path(chroma_dir) if chroma_dir is not None else Path(s.chroma_dir)
    collection = collection or collection_name(s)
    by_id = {d.metadata["doc_id"]: d for d in load_chunks(Path(s.knowledge_dir), s.knowledge_rule_prefixes)}
    full = {"mode": "full", "added": len(by_id), "updated": 0, "removed": 0, "unchanged": 0, "chunks": len(by_id)}
    if not (chroma_dir / f"{collection}.fingerprint").exists() or not (chroma_dir / "chroma.sqlite3").exists():
        return full
    client = chromadb.PersistentClient(path=str(chroma_dir))
    try:
        col = client.get_collection(collection)
    except Exception:  # noqa: BLE001 - 컬렉션이 없으면(이름이 바뀐 임베딩 모델 등) 처음 적재와 같다
        return full
    got = col.get(include=["documents"])
    if not got["ids"]:
        return full
    added, changed, removed = diff_chunks(dict(zip(got["ids"], got["documents"])), by_id)
    mode = "incremental" if (added or changed or removed) else "unchanged"
    return {"mode": mode, "added": len(added), "updated": len(changed), "removed": len(removed),
            "unchanged": len(by_id) - len(added) - len(changed), "chunks": len(by_id)}


def sync_knowledge(
    settings: Settings | None = None,
    embeddings: Any = None,
    chroma_dir: Path | str | None = None,
    collection: str | None = None,
) -> dict[str, Any]:
    """지식 폴더와 벡터DB 를 맞춘다. 바뀐 조각만 다시 임베딩하고, 컬렉션은 지우지 않는다.

    서버가 떠 있는 동안 호출해도 진행 중인 검색이 깨지지 않도록(컬렉션을 지우면 열려 있는 검색기가 죽는다)
    추가·수정은 upsert, 사라진 조각은 개별 삭제로 처리한다. 처음 적재(지문 파일이 없거나 컬렉션이 빔)는 전체 적재다.
    반환: {"mode": full|incremental|unchanged, "added", "updated", "removed", "unchanged", "chunks"}
    """
    from langchain_chroma import Chroma

    from src.core.llm import get_embeddings

    s = settings or get_settings()
    chroma_dir = Path(chroma_dir) if chroma_dir is not None else Path(s.chroma_dir)
    collection = collection or collection_name(s)
    chroma_dir.mkdir(parents=True, exist_ok=True)
    docs = load_chunks(Path(s.knowledge_dir), s.knowledge_rule_prefixes)
    by_id = {d.metadata["doc_id"]: d for d in docs}
    fp = _fingerprint(docs, "|".join(embed_signature(s)) if embed_signature(s) != DEFAULT_EMBED_SIGNATURE else "")
    marker = chroma_dir / f"{collection}.fingerprint"
    emb = embeddings or get_embeddings(s)
    store = Chroma(collection_name=collection, embedding_function=emb, persist_directory=str(chroma_dir))

    if not marker.exists() or store._collection.count() == 0:
        build_vectorstore(emb, chroma_dir, collection, rebuild=True, settings=s)
        return {"mode": "full", "added": len(by_id), "updated": 0, "removed": 0, "unchanged": 0, "chunks": len(by_id)}

    got = store.get(include=["documents"])
    added, changed, removed = diff_chunks(dict(zip(got["ids"], got["documents"])), by_id)
    if removed:
        store.delete(ids=removed)
    todo = [by_id[i] for i in added + changed]
    if todo:
        store.add_documents(todo, ids=[d.metadata["doc_id"] for d in todo])
    marker.write_text(fp, encoding="utf-8")  # 모두 끝난 뒤에만 쓴다(중간에 실패하면 다음 기동 때 전체를 다시 맞춘다)
    mode = "incremental" if (added or changed or removed) else "unchanged"
    return {"mode": mode, "added": len(added), "updated": len(changed), "removed": len(removed),
            "unchanged": len(by_id) - len(added) - len(changed), "chunks": len(by_id)}


def get_retriever(
    embeddings: Any = None,
    chroma_dir: Path | str | None = None,
    rebuild: bool = False,
    pool: int = 6,
    settings: Settings | None = None,
) -> Any:
    """BM25(0.3) + 벡터(0.7) 하이브리드 검색기를 만든다. 각 검색기는 상위 `pool` 개를 가져와 합친다."""
    s = settings or get_settings()
    store = build_vectorstore(embeddings, chroma_dir, rebuild=rebuild, settings=s)
    return make_hybrid(store, load_chunks(Path(s.knowledge_dir), s.knowledge_rule_prefixes), pool)


HYBRID_WEIGHTS = (0.3, 0.7)  # (BM25, 벡터)


def make_hybrid(store: Any, docs: list[Document], pool: int = 6) -> Any:
    """이미 열린 벡터 저장소와 조각 목록으로 BM25(0.3) + 벡터(0.7) 하이브리드 검색기를 조립한다(적재는 하지 않는다)."""
    from langchain_classic.retrievers import EnsembleRetriever
    from langchain_community.retrievers import BM25Retriever

    bm25 = BM25Retriever.from_documents(docs, preprocess_func=tokenize)
    bm25.k = pool
    vector = store.as_retriever(search_kwargs={"k": pool})  # k 는 search_kwargs 로 넘겨야 적용된다
    return EnsembleRetriever(retrievers=[bm25, vector], weights=list(HYBRID_WEIGHTS))


def main() -> None:
    """간단한 점검용 CLI: 적재(필요 시)하고 질의 결과 상위 문서를 출력한다."""
    ap = argparse.ArgumentParser(description="지식 문서 검색 점검")
    ap.add_argument("--query", default="")
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("-k", type=int, default=4)
    args = ap.parse_args()
    retriever = get_retriever(rebuild=args.rebuild)
    if args.query:
        for d in retriever.invoke(args.query)[: args.k]:
            print(d.metadata["doc_id"], "|", d.metadata["title"])
    else:
        print("적재 완료:", len(load_chunks()), "청크")


if __name__ == "__main__":
    main()
