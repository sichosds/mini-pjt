"""RAG 파이프라인: `data/*.md` 를 규칙 ID 단위로 청킹해 Chroma 에 넣고, BM25(Kiwi)와 합친 하이브리드 검색기를 만든다.

문서 ID 규칙: `doc_id = <파일명>#<규칙ID>` (예: `coding_rules_sql.md#CR-SQL-001`).
실행: `python -m src.retriever --query "SQL 문자열 연결" [--rebuild]`
"""
from __future__ import annotations

import argparse
import hashlib
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from langchain_core.documents import Document

from src.settings import CHROMA_DIR, COLLECTION_NAME, DATA_DIR, Settings, get_settings

_RULE_HEADING = re.compile(r"^((?:CR|FD)-[A-Z]{2,3}-\d{3})\s+(.*)$")
_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:-[A-Za-z0-9]+)*")
_KEEP_TAGS = {"NNG", "NNP", "NNB", "NR", "NP", "VV", "VA", "SL", "SN"}
RULE_FILES = ("coding_rules_", "api_conventions")  # 이 접두사로 시작하면 kind=rule, 아니면 feature


# ── 청킹 ────────────────────────────────────────────────────────


def load_chunks(data_dir: Path = DATA_DIR) -> list[Document]:
    """`data/*.md`(README 제외)를 `## 규칙ID 제목` 단위로 나눠 Document 리스트로 만든다."""
    docs: list[Document] = []
    for md in sorted(Path(data_dir).glob("*.md")):
        if md.name.lower() == "readme.md":
            continue
        text = md.read_text(encoding="utf-8")
        title_m = re.search(r"^#\s+(.+)$", text, re.M)
        title = title_m.group(1).strip() if title_m else md.stem
        kind = "rule" if md.name.startswith(RULE_FILES) else "feature"
        for section in re.split(r"^##\s+", text, flags=re.M)[1:]:
            head, _, body = section.partition("\n")
            m = _RULE_HEADING.match(head.strip())
            if not m:
                continue
            rule_id, rule_title = m.group(1), m.group(2).strip()
            docs.append(
                Document(
                    page_content=f"[{title}] {rule_id} {rule_title}\n{body.strip()}",
                    metadata={
                        "doc_id": f"{md.name}#{rule_id}",
                        "rule_id": rule_id,
                        "source": md.name,
                        "kind": kind,
                        "title": rule_title,
                    },
                )
            )
    return docs


def _fingerprint(docs: list[Document]) -> str:
    h = hashlib.sha256()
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
    chroma_dir: Path = CHROMA_DIR,
    collection: str = COLLECTION_NAME,
    rebuild: bool = False,
    settings: Settings | None = None,
) -> Any:
    """Chroma 컬렉션을 만든다. 문서 내용이 바뀌었거나 `rebuild` 면 지우고 다시 적재한다(멱등).

    문서를 고치면 청크 지문이 달라져 자동으로 재적재된다. 임베딩 모델은 적재와 질의에서 같아야 한다.
    """
    from langchain_chroma import Chroma

    from src.llm import get_embeddings

    emb = embeddings or get_embeddings(settings or get_settings())
    chroma_dir = Path(chroma_dir)
    chroma_dir.mkdir(parents=True, exist_ok=True)
    docs = load_chunks()
    fp = _fingerprint(docs)
    marker = chroma_dir / f"{collection}.fingerprint"

    def open_store() -> Any:
        return Chroma(collection_name=collection, embedding_function=emb, persist_directory=str(chroma_dir))

    store = open_store()
    same = marker.exists() and marker.read_text(encoding="utf-8").strip() == fp
    if rebuild or not same or store._collection.count() != len(docs):
        store.delete_collection()
        store = open_store()
        store.add_documents(docs, ids=[d.metadata["doc_id"] for d in docs])
        marker.write_text(fp, encoding="utf-8")
    return store


def get_retriever(
    embeddings: Any = None,
    chroma_dir: Path = CHROMA_DIR,
    rebuild: bool = False,
    pool: int = 6,
    settings: Settings | None = None,
) -> Any:
    """BM25(0.3) + 벡터(0.7) 하이브리드 검색기를 만든다. 각 검색기는 상위 `pool` 개를 가져와 합친다."""
    from langchain_classic.retrievers import EnsembleRetriever
    from langchain_community.retrievers import BM25Retriever

    store = build_vectorstore(embeddings, chroma_dir, rebuild=rebuild, settings=settings)
    bm25 = BM25Retriever.from_documents(load_chunks(), preprocess_func=tokenize)
    bm25.k = pool
    vector = store.as_retriever(search_kwargs={"k": pool})  # k 는 search_kwargs 로 넘겨야 적용된다
    return EnsembleRetriever(retrievers=[bm25, vector], weights=[0.3, 0.7])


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
