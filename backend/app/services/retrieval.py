"""Local embeddings plus the Postgres hybrid RRF query."""

from __future__ import annotations

import asyncio

import asyncpg
from fastembed import TextEmbedding

from app.db.queries import hybrid_rrf_search

_model: TextEmbedding | None = None


def _model_instance() -> TextEmbedding:
    global _model
    if _model is None:
        _model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
    return _model


def _embed_sync(text: str) -> list[float]:
    vector = next(_model_instance().embed([text]))
    return [float(value) for value in vector]


async def retrieve_statutes(conn: asyncpg.Connection, query_text: str, top_k: int = 6) -> list[dict]:
    embedding = await asyncio.to_thread(_embed_sync, query_text)
    if len(embedding) != 384:
        raise RuntimeError(f"expected 384 dimensions, got {len(embedding)}")
    return await hybrid_rrf_search(conn, embedding, query_text, top_k=top_k)
