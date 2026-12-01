from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.core import (
    SUPPORTED_EXTENSIONS, HybridRetriever, chunk_text,
    extract_document, sha256_bytes,
)

DATA_DIR = Path(os.getenv("DOCFLOW_DATA_DIR", "./data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "docflow.sqlite3"
CHUNK_SIZE = int(os.getenv("DOCFLOW_CHUNK_SIZE", "1000"))
CHUNK_OVERLAP = int(os.getenv("DOCFLOW_CHUNK_OVERLAP", "160"))
MAX_UPLOAD_MB = int(os.getenv("DOCFLOW_MAX_UPLOAD_MB", "25"))

app = FastAPI(
    title="DocFlow Retrieval Pro",
    description="Document ingestion, hybrid retrieval, and library management.",
    version="1.0.0",
)
retriever = HybridRetriever()


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            extension TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            sha256 TEXT NOT NULL UNIQUE,
            extracted_chars INTEGER NOT NULL DEFAULT 0,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            chunk_index INTEGER NOT NULL,
            page INTEGER,
            content TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);
        """)


def rebuild_index():
    with connect() as conn:
        rows = conn.execute("""
            SELECT c.id, c.document_id, c.chunk_index, c.page, c.content,
                   d.filename
            FROM chunks c JOIN documents d ON d.id = c.document_id
            ORDER BY c.id
        """).fetchall()
    retriever.build([dict(row) for row in rows])


def document_payload(row):
    return {
        "id": row["id"], "filename": row["filename"],
        "extension": row["extension"], "size_bytes": row["size_bytes"],
        "extracted_chars": row["extracted_chars"],
        "chunk_count": row["chunk_count"], "created_at": row["created_at"],
    }


@app.on_event("startup")
def startup():
    init_db()
    rebuild_index()


@app.get("/")
def dashboard():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "indexed_chunks": len(retriever.records), "database": str(DB_PATH)}


@app.get("/api/stats")
def stats():
    with connect() as conn:
        doc_count = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        chunk_count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        total_bytes = conn.execute("SELECT COALESCE(SUM(size_bytes),0) FROM documents").fetchone()[0]
        total_chars = conn.execute("SELECT COALESCE(SUM(extracted_chars),0) FROM documents").fetchone()[0]
        types = conn.execute(
            "SELECT extension, COUNT(*) AS count FROM documents GROUP BY extension ORDER BY count DESC"
        ).fetchall()
    return {
        "documents": doc_count, "chunks": chunk_count, "storage_bytes": total_bytes,
        "extracted_characters": total_chars,
        "file_types": [{"extension": r["extension"], "count": r["count"]} for r in types],
    }


@app.get("/api/documents")
def list_documents(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    q: Optional[str] = None,
):
    sql = "SELECT * FROM documents"
    params = []
    if q:
        sql += " WHERE filename LIKE ?"
        params.append(f"%{q}%")
    sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {"items": [document_payload(r) for r in rows], "limit": limit, "offset": offset}


@app.get("/api/documents/{document_id}")
def get_document(document_id: int):
    with connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Document not found")
        sample = conn.execute(
            "SELECT id, chunk_index, page, substr(content,1,350) AS preview "
            "FROM chunks WHERE document_id=? ORDER BY chunk_index LIMIT 10",
            (document_id,),
        ).fetchall()
    return {**document_payload(row), "sample_chunks": [dict(r) for r in sample]}


@app.post("/api/documents")
async def upload_document(file: UploadFile = File(...)):
    filename = Path(file.filename or "upload").name
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(415, f"Supported formats: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
    data = await file.read()
    if not data:
        raise HTTPException(400, "The uploaded file is empty")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"Maximum upload size is {MAX_UPLOAD_MB} MB")

    digest = sha256_bytes(data)
    with connect() as conn:
        existing = conn.execute("SELECT id, filename FROM documents WHERE sha256=?", (digest,)).fetchone()
        if existing:
            raise HTTPException(409, f"Duplicate file already exists as document #{existing['id']}: {existing['filename']}")

    try:
        text, source_parts = extract_document(filename, data)
    except Exception as exc:
        raise HTTPException(422, f"Could not read document: {exc}") from exc
    pieces = chunk_text(text, CHUNK_SIZE, CHUNK_OVERLAP)
    if not pieces:
        raise HTTPException(422, "No extractable text found in this document. Scanned PDFs may need OCR.")

    stored_name = f"{digest}{extension}"
    (DATA_DIR / stored_name).write_bytes(data)
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        cur = conn.execute("""
            INSERT INTO documents
            (filename, stored_name, extension, size_bytes, sha256, extracted_chars, chunk_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (filename, stored_name, extension, len(data), digest, len(text), len(pieces), now))
        doc_id = cur.lastrowid

        # PDF chunks are mapped to page metadata by matching their text segment.
        page_texts = [(p.get("page"), p.get("text", "")) for p in source_parts]
        for index, piece in enumerate(pieces):
            page_no = None
            if extension == ".pdf":
                for page, page_text in page_texts:
                    if page_text and piece[:80].strip() in page_text:
                        page_no = page
                        break
            conn.execute(
                "INSERT INTO chunks (document_id, chunk_index, page, content) VALUES (?, ?, ?, ?)",
                (doc_id, index, page_no, piece),
            )
    rebuild_index()
    return {"message": "Document ingested", "document_id": doc_id, "filename": filename,
            "characters": len(text), "chunks": len(pieces), "sha256": digest}


@app.delete("/api/documents/{document_id}")
def delete_document(document_id: int):
    with connect() as conn:
        row = conn.execute("SELECT stored_name FROM documents WHERE id=?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Document not found")
        conn.execute("DELETE FROM documents WHERE id=?", (document_id,))
    stored = DATA_DIR / row["stored_name"]
    if stored.exists():
        stored.unlink()
    rebuild_index()
    return {"message": f"Document {document_id} deleted"}


@app.post("/api/reindex")
def reindex():
    rebuild_index()
    return {"message": "Search index rebuilt", "indexed_chunks": len(retriever.records)}


@app.get("/api/search")
def search(
    q: str = Query(..., min_length=1, max_length=500),
    top_k: int = Query(5, ge=1, le=20),
    document_id: Optional[int] = None,
):
    results = retriever.search(q, top_k=top_k if document_id is None else 100)
    if document_id is not None:
        results = [r for r in results if r["document_id"] == document_id][:top_k]
    return {"query": q, "count": len(results), "results": results}


@app.delete("/api/library")
def clear_library(confirm: bool = Query(False)):
    if not confirm:
        raise HTTPException(400, "Pass confirm=true to permanently clear the library")
    with connect() as conn:
        conn.execute("DELETE FROM documents")
    for path in DATA_DIR.iterdir():
        if path.is_file() and path.suffix in SUPPORTED_EXTENSIONS:
            path.unlink()
    rebuild_index()
    return {"message": "Library cleared"}


app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
