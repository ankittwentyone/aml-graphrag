"""Load the local UAPA sample list and embed PMLA / FIU markdown.

Connects as aml_migrate. Embeddings are 384-d BAAI/bge-small-en-v1.5.
The watchlist file is a fictional sample for tests, not an official UAPA extract.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from fastembed import TextEmbedding

from db import ROOT, connect

FIXTURE_UAPA = Path(__file__).resolve().parent / "fixtures" / "local_uapa.csv"
RAW_UAPA = ROOT / "data" / "raw" / "local_uapa.csv"
PMLA_DIR = ROOT / "data" / "pmla"
MODEL = "BAAI/bge-small-en-v1.5"


def ensure_inputs() -> None:
    RAW_UAPA.parent.mkdir(parents=True, exist_ok=True)
    PMLA_DIR.mkdir(parents=True, exist_ok=True)
    if not RAW_UAPA.exists():
        shutil.copyfile(FIXTURE_UAPA, RAW_UAPA)
    if not any(PMLA_DIR.glob("*.md")):
        raise SystemExit(f"No markdown files in {PMLA_DIR}")


def chunks_from_markdown(path: Path) -> list[tuple[str, str, str]]:
    text = path.read_text(encoding="utf-8").strip()
    parts = [part.strip() for part in text.split("\n# ") if part.strip()]
    chunks: list[tuple[str, str, str]] = []
    for index, part in enumerate(parts):
        lines = part.splitlines()
        heading = lines[0].lstrip("# ").strip()
        body = "\n".join(lines[1:]).strip() or heading
        chunk_id = f"{path.stem}:{index}"
        chunks.append((chunk_id, heading, f"{heading}\n{body}"))
    return chunks


def vector_literal(values) -> str:
    return "[" + ",".join(f"{float(value):.7f}" for value in values) + "]"


def main() -> None:
    ensure_inputs()
    names: list[tuple[str, str]] = []
    with RAW_UAPA.open(encoding="utf-8") as handle:
        next(handle)
        for line in handle:
            name, list_name = line.strip().split(",", 1)
            names.append((name, list_name))

    documents = []
    for path in sorted(PMLA_DIR.glob("*.md")):
        for chunk_id, section, body in chunks_from_markdown(path):
            documents.append((chunk_id, path.name, section, body))

    model = TextEmbedding(model_name=MODEL)
    embeddings = list(model.embed([item[3] for item in documents]))
    if embeddings and len(embeddings[0]) != 384:
        raise SystemExit(f"expected 384 dimensions, got {len(embeddings[0])}")

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE watchlist_names RESTART IDENTITY")
            cur.executemany(
                "INSERT INTO watchlist_names (name, list) VALUES (%s, %s)",
                names,
            )
            cur.execute("TRUNCATE statute_chunks")
            for (chunk_id, source, section, body), embedding in zip(documents, embeddings, strict=True):
                cur.execute(
                    """
                    INSERT INTO statute_chunks (chunk_id, source, section, body, embedding)
                    VALUES (%s, %s, %s, %s, %s::vector)
                    """,
                    (chunk_id, source, section, body, vector_literal(embedding)),
                )
        conn.commit()
    print(f"watchlist_names={len(names)} statute_chunks={len(documents)} model={MODEL}")


if __name__ == "__main__":
    main()
