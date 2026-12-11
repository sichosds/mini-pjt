"""검색 확인기: 질문을 넣으면 RAG 가 어떤 지식 조각을 몇 위로 가져오는지 보여 준다.

- 서비스와 같은 하이브리드 검색(BM25 0.3 + 벡터 0.7)으로 상위 k개를 내고, 조각마다 BM25 순위·벡터 순위·거리(작을수록 가깝다)를 함께 보인다.
- 벡터DB 는 **읽기만** 한다(다시 적재하지 않는다). 문서가 바뀌었는데 reindex 전이면 그 사실을 알린다.
- `--file probes.csv` 로 여러 질문을 한꺼번에 돌려 기대한 조각이 상위 k 안에 들었는지(hit@k, MRR) 센다.
  CSV 열: `question,expected` — expected 는 doc_id(`경로#제목`)나 규칙 ID(`CR-SQL-001`)이며 여러 개면 세미콜론(;)으로 구분.

실행: python scripts/search_probe.py "질문" [-k 5]
      python scripts/search_probe.py --file probes.csv [-k 5]
      python scripts/search_probe.py            (질문을 차례로 입력, 빈 줄이면 끝)
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class Probe:
    """벡터DB 를 읽기 전용으로 열고 BM25·벡터·하이브리드 결과를 함께 돌려준다."""

    def __init__(self, settings: Any = None, embeddings: Any = None, pool: int = 10) -> None:
        """적재된 벡터DB 가 없으면 ValueError(안내 문구)를 던진다. 적재는 하지 않는다."""
        from langchain_chroma import Chroma

        from src.core.llm import get_embeddings
        from src.core.settings import get_settings
        from src.retriever import collection_name, load_chunks, make_hybrid, preview_sync

        s = settings or get_settings()
        self.pending = preview_sync(s)
        if self.pending["mode"] == "full":
            raise ValueError("적재된 지식이 없습니다(또는 임베딩 모델이 바뀌어 새 컬렉션이 필요합니다). 먼저 scripts/reindex 를 실행해 주세요")
        docs = load_chunks(Path(s.knowledge_dir), s.knowledge_rule_prefixes)
        self.store = Chroma(collection_name=collection_name(s), embedding_function=embeddings or get_embeddings(s),
                            persist_directory=str(s.chroma_dir))
        self.hybrid = make_hybrid(self.store, docs, pool)
        self.bm25 = self.hybrid.retrievers[0]
        self.pool = pool

    def search(self, question: str, k: int = 5) -> list[dict[str, Any]]:
        """질문 하나의 상위 k개: [{"rank", "doc_id", "rule_id", "bm25", "vector", "distance", "preview"}]. 순위가 없으면 0."""
        bm25_rank = {d.metadata["doc_id"]: i for i, d in enumerate(self.bm25.invoke(question), 1)}
        vec = self.store.similarity_search_with_score(question, k=self.pool)
        vec_rank = {d.metadata["doc_id"]: (i, round(float(score), 3)) for i, (d, score) in enumerate(vec, 1)}
        rows = []
        for i, d in enumerate(self.hybrid.invoke(question)[:k], 1):
            did = d.metadata["doc_id"]
            body = " ".join(d.page_content.split("\n", 1)[-1].split())
            rows.append({"rank": i, "doc_id": did, "rule_id": d.metadata.get("rule_id", ""), "bm25": bm25_rank.get(did, 0),
                         "vector": vec_rank.get(did, (0, None))[0], "distance": vec_rank.get(did, (0, None))[1], "preview": body[:60]})
        return rows


def matches(row: dict[str, Any], expected: str) -> bool:
    """기대값이 조각의 doc_id 전체·규칙 ID·`#` 뒤 제목 중 하나와 같으면 참."""
    e = expected.strip()
    return bool(e) and e in (row["doc_id"], row["rule_id"], row["doc_id"].split("#", 1)[-1])


def score_probes(probe: Probe, items: list[tuple[str, list[str]]], k: int) -> dict[str, Any]:
    """여러 질문의 hit@k 와 MRR(첫 정답 순위의 역수 평균)을 센다. 놓친 질문 목록도 돌려준다."""
    hits, rr, misses = 0, 0.0, []
    for q, expected in items:
        rows = probe.search(q, k)
        first = next((r["rank"] for r in rows if any(matches(r, e) for e in expected)), 0)
        if first:
            hits += 1
            rr += 1 / first
        else:
            misses.append({"question": q, "expected": expected, "got": [r["doc_id"] for r in rows]})
    n = len(items) or 1
    return {"total": len(items), "hits": hits, "hit_at_k": round(hits / n, 3), "mrr": round(rr / n, 3), "misses": misses}


def read_probes(path: Path) -> list[tuple[str, list[str]]]:
    """`question,expected` CSV(UTF-8, BOM 허용)를 읽는다. expected 는 세미콜론으로 여러 개."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [(r["question"].strip(), [x.strip() for x in (r.get("expected") or "").split(";") if x.strip()])
                for r in csv.DictReader(f) if (r.get("question") or "").strip()]


def show(rows: list[dict[str, Any]]) -> None:
    """한 질문의 결과를 표로 출력한다."""
    if not rows:
        print("  (결과 없음)")
        return
    for r in rows:
        dist = f"{r['distance']:.3f}" if r["distance"] is not None else "  -  "
        print(f"  {r['rank']:>2}. {r['doc_id']}")
        print(f"      BM25 {r['bm25'] or '-':>2}위 · 벡터 {r['vector'] or '-':>2}위(거리 {dist}) | {r['preview']}")


def main() -> int:
    """명령줄 진입점."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="지식 검색 결과를 확인한다(벡터DB 는 읽기만 한다).")
    ap.add_argument("question", nargs="?", default="", help="검색할 질문")
    ap.add_argument("-k", type=int, default=5, help="보여 줄 상위 개수(기본 5)")
    ap.add_argument("--file", default="", help="question,expected 열이 있는 CSV — hit@k·MRR 을 센다")
    args = ap.parse_args()
    try:
        probe = Probe(pool=max(10, args.k))
    except ValueError as e:
        print(str(e))
        return 1
    except Exception as e:  # noqa: BLE001 - 자격 증명·임베딩 오류를 traceback 대신 안내로
        print(f"검색기를 열지 못했습니다({type(e).__name__}). `python -m src.ops.doctor` 로 임베딩 설정을 점검해 주세요")
        return 1
    p = probe.pending
    if p["mode"] == "incremental":
        print(f"주의: 지식 문서가 바뀌었지만 아직 반영되지 않았습니다(새로 {p['added']} · 수정 {p['updated']} · 삭제 {p['removed']}). "
              "벡터 순위는 반영 전 기준입니다. scripts/reindex 를 실행해 주세요.\n")

    if args.file:
        items = read_probes(Path(args.file))
        res = score_probes(probe, items, args.k)
        print(f"질문 {res['total']}개 · hit@{args.k} {res['hit_at_k']} ({res['hits']}/{res['total']}) · MRR {res['mrr']}")
        for m in res["misses"]:
            print(f"\n놓침: {m['question']}\n  기대: {'; '.join(m['expected'])}\n  결과: {', '.join(m['got'])}")
        return 0
    if args.question:
        print(f"질문: {args.question}")
        show(probe.search(args.question, args.k))
        return 0
    while True:
        try:
            q = input("\n질문(빈 줄이면 끝): ").strip()
        except EOFError:
            break
        if not q:
            break
        show(probe.search(q, args.k))
    return 0


if __name__ == "__main__":
    sys.exit(main())
