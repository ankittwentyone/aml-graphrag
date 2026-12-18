"""Compare dense, sparse, and hybrid statute retrieval on the 25-query set."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
from pathlib import Path

import asyncpg
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.db.postgres import _prepare
from app.db.queries import hybrid_rrf_search
from app.services.retrieval import _embed_sync

API = "postgresql://aml_api:aml_api_dev@127.0.0.1:5432/aml"
QUERIES = Path(__file__).with_name("pmla_queries.json")


def _dcg(gains: list[int]) -> float:
    return sum(gain / math.log2(index + 2) for index, gain in enumerate(gains))


def _hit(section: str, relevant: set[str]) -> bool:
    return any(section == label or section.startswith(label) for label in relevant)


def _ndcg(ranked: list[str], relevant: set[str], k: int = 5) -> float:
    gains = [1 if _hit(section, relevant) else 0 for section in ranked[:k]]
    ideal = sorted(gains, reverse=True)
    denom = _dcg(ideal)
    return _dcg(gains) / denom if denom else 0.0


def _recall(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    if not relevant:
        return 0.0
    found = {label for label in relevant if any(_hit(section, {label}) for section in ranked[:k])}
    return len(found) / len(relevant)


async def _dense(conn: asyncpg.Connection, embedding: list[float]) -> list[str]:
    literal = "[" + ",".join(f"{value:.7f}" for value in embedding) + "]"
    rows = await conn.fetch(
        """
        SELECT section FROM statute_chunks
        ORDER BY embedding <=> $1::vector
        LIMIT 10
        """,
        literal,
    )
    return [row["section"] for row in rows]


async def _sparse(conn: asyncpg.Connection, query: str) -> list[str]:
    rows = await conn.fetch(
        """
        SELECT section
        FROM statute_chunks, websearch_to_tsquery('english', $1) q
        WHERE tsv @@ q
        ORDER BY ts_rank_cd(tsv, q) DESC
        LIMIT 10
        """,
        query,
    )
    return [row["section"] for row in rows]


async def _jina(query: str) -> list[float]:
    key = os.environ.get("JINA_API_KEY", "")
    if not key:
        raise SystemExit("JINA_API_KEY is not set")
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(
            "https://api.jina.ai/v1/embeddings",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "jina-embeddings-v3", "input": [query]},
        )
        response.raise_for_status()
        return response.json()["data"][0]["embedding"]


async def main(use_jina: bool) -> None:
    queries = json.loads(QUERIES.read_text(encoding="utf-8"))
    pool = await asyncpg.create_pool(API, min_size=1, max_size=2, init=_prepare, command_timeout=10)
    scores = {name: {"ndcg": [], "recall": []} for name in ("dense", "sparse", "hybrid")}
    async with pool.acquire() as conn:
        chunk_count = await conn.fetchval("SELECT count(*) FROM statute_chunks")
        for item in queries:
            relevant = set(item["relevant"])
            embedding = await asyncio.to_thread(_embed_sync, item["query"])
            if use_jina:
                embedding = await _jina(item["query"])
            dense = await _dense(conn, embedding) if not use_jina else []
            sparse = await _sparse(conn, item["query"])
            hybrid_rows = await hybrid_rrf_search(conn, embedding, item["query"], top_k=10) if not use_jina else []
            hybrid = [row["section"] for row in hybrid_rows]
            ranked = {"dense": dense, "sparse": sparse, "hybrid": hybrid}
            if use_jina:
                raise SystemExit(
                    "Jina vectors are not 384-d, and statute_chunks stores BAAI/bge-small-en-v1.5. "
                    "Rerun without --use-jina."
                )
            for name, sections in ranked.items():
                if name not in scores:
                    continue
                scores[name]["ndcg"].append(_ndcg(sections, relevant))
                scores[name]["recall"].append(_recall(sections, relevant))
    await pool.close()
    print(f"queries={len(queries)} chunks={chunk_count}")
    print("Recall@10 is measured on a corpus smaller than 10 chunks, so a hit anywhere in the corpus counts.")
    for name, values in scores.items():
        if not values["ndcg"]:
            continue
        ndcg = sum(values["ndcg"]) / len(values["ndcg"])
        recall = sum(values["recall"]) / len(values["recall"])
        print(f"{name}: nDCG@5={ndcg:.3f} Recall@10={recall:.3f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--use-jina", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.use_jina))
