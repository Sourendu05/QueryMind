"""Runbook search (RAG): find the written procedure that matches a question.

python -m app.rag ingest
python -m app.rag search "query is slow"
"""

import sys
from pathlib import Path

from pydantic import BaseModel

from app.config import get_settings
from app.db import connect
from app.llm import embed_document, embed_query, embedding_model_name
from app.tables import create_tables

RUNBOOKS = Path(__file__).parent.parent / "runbooks"
MAX_CHUNK_CHARS = 1500  # a long runbook is stored in pieces of about this size
TOP_K = 3
# A runbook that scores lower than this does not count as evidence.
MIN_SCORE = {"custom": 0.55, "fake": 0.1}


class Evidence(BaseModel):
    doc_id: str
    version: str
    text: str
    score: float


def read_runbook(content: str) -> tuple[str, str, list[str]]:
    """Return doc_id, version and the body cut into chunks at line ends."""
    lines = content.splitlines()
    doc_id = lines[0].removeprefix("doc_id:").strip()
    version = lines[1].removeprefix("version:").strip()

    chunks = []
    current = ""
    for line in lines[2:]:
        if current and len(current) + len(line) > MAX_CHUNK_CHARS:
            chunks.append(current.strip())
            current = ""
        current += line + "\n"
    if current.strip():
        chunks.append(current.strip())
    return doc_id, version, chunks


def ingest() -> int:
    """Store every runbook with its vector. Old rows are updated, never deleted."""
    model = embedding_model_name()
    rows = []
    for path in sorted(RUNBOOKS.glob("*.md")):
        doc_id, version, chunks = read_runbook(path.read_text(encoding="utf-8"))
        for number, text in enumerate(chunks):
            vector = str(embed_document(text))
            rows.append((doc_id, number, version, model, text, vector))
    if not rows:
        raise RuntimeError(f"no runbooks found in {RUNBOOKS}")

    with connect("agent") as conn:  # all rows are saved, or none
        for row in rows:
            conn.execute(
                "INSERT INTO runbook_chunks VALUES (%s, %s, %s, %s, %s, %s::vector, now())"
                " ON CONFLICT (doc_id, chunk_no) DO UPDATE SET version = excluded.version,"
                " model = excluded.model, text = excluded.text,"
                " embedding = excluded.embedding, ingested_at = excluded.ingested_at",
                row)
    return len(rows)


def search(question: str) -> list[Evidence]:
    """The closest runbooks. An empty list means: no evidence."""
    vector = str(embed_query(question))
    with connect("agent") as conn:
        # <=> is the distance between two vectors. Only the latest ingest is searched.
        rows = conn.execute(
            "SELECT doc_id, version, text, 1 - (embedding <=> %s::vector) AS score"
            " FROM runbook_chunks WHERE model = %s"
            " AND ingested_at = (SELECT max(ingested_at) FROM runbook_chunks)"
            " ORDER BY score DESC, doc_id LIMIT %s",
            (vector, embedding_model_name(), TOP_K)).fetchall()

    minimum = MIN_SCORE[get_settings().llm_provider]
    found = []
    for doc_id, version, text, score in rows:
        if score >= minimum:
            found.append(Evidence(doc_id=doc_id, version=version, text=text,
                                  score=round(score, 4)))
    return found


def command_line(arguments: list[str]) -> None:
    create_tables()
    if arguments == ["ingest"]:
        print(f"ingested {ingest()} chunks with {embedding_model_name()}")
    elif len(arguments) == 2 and arguments[0] == "search":
        found = search(arguments[1])
        if not found:
            print("no evidence")
        for item in found:
            title = item.text.splitlines()[0]
            print(f"{item.score}  {item.doc_id} v{item.version}  {title}")
    else:
        sys.exit('usage: python -m app.rag ingest | search "question"')


if __name__ == "__main__":
    command_line(sys.argv[1:])
