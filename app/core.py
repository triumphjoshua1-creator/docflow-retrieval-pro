"""Core document extraction, chunking, and retrieval utilities."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path
from typing import Iterable

from docx import Document as DocxDocument
from pypdf import PdfReader
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".csv", ".json"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_document(filename: str, data: bytes) -> tuple[str, list[dict]]:
    """Return extracted text and lightweight source metadata."""
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {suffix or 'no extension'}")

    if suffix == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        pages = []
        for page_no, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            if text.strip():
                pages.append({"text": text, "page": page_no})
        return "\n".join(p["text"] for p in pages), pages

    if suffix == ".docx":
        doc = DocxDocument(io.BytesIO(data))
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        text = "\n".join(paragraphs)
        return text, [{"text": text, "page": None}]

    decoded = data.decode("utf-8-sig", errors="replace")
    if suffix == ".csv":
        rows = list(csv.reader(io.StringIO(decoded)))
        text = "\n".join(" | ".join(cell.strip() for cell in row) for row in rows)
    elif suffix == ".json":
        try:
            text = json.dumps(json.loads(decoded), ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            text = decoded
    else:
        text = decoded
    return text, [{"text": text, "page": None}]


def chunk_text(text: str, size: int = 1000, overlap: int = 160) -> list[str]:
    """Split text on sensible boundaries, with a character-window fallback."""
    if size < 100:
        raise ValueError("chunk size must be at least 100 characters")
    if overlap < 0 or overlap >= size:
        raise ValueError("overlap must be non-negative and smaller than chunk size")

    normalized = re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n")).strip()
    if not normalized:
        return []

    # First split into paragraphs, then pack paragraphs up to the target size.
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", normalized) if p.strip()]
    packed: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(paragraph) > size:
            if current:
                packed.append(current)
                current = ""
            step = size - overlap
            packed.extend(paragraph[i:i + size] for i in range(0, len(paragraph), step))
        elif not current:
            current = paragraph
        elif len(current) + len(paragraph) + 2 <= size:
            current += "\n\n" + paragraph
        else:
            packed.append(current)
            current = paragraph
    if current:
        packed.append(current)

    # Add tail overlap to subsequent chunks for continuity.
    result: list[str] = []
    for i, part in enumerate(packed):
        if i and overlap and len(part) < size:
            prefix = packed[i - 1][-overlap:]
            part = prefix + "\n" + part
        result.append(part)
    return result


class HybridRetriever:
    """In-memory TF-IDF + token overlap ranker over persisted chunk records."""

    def __init__(self):
        self.vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2))
        self.records: list[dict] = []
        self.matrix = None

    def build(self, records: Iterable[dict]) -> None:
        self.records = list(records)
        self.matrix = None
        if self.records:
            corpus = [r["content"] for r in self.records]
            self.matrix = self.vectorizer.fit_transform(corpus)

    def search(self, query: str, top_k: int = 5) -> list[dict]:
        if not self.records or self.matrix is None:
            return []
        query = query.strip()
        if not query:
            return []
        qv = self.vectorizer.transform([query])
        tfidf_scores = cosine_similarity(qv, self.matrix).ravel()
        terms = {t.lower() for t in re.findall(r"\b[\w'-]+\b", query) if len(t) > 1}
        ranked = []
        for idx, record in enumerate(self.records):
            content_terms = set(re.findall(r"\b[\w'-]+\b", record["content"].lower()))
            overlap = len(terms & content_terms) / max(1, len(terms))
            score = 0.78 * float(tfidf_scores[idx]) + 0.22 * overlap
            if score > 0:
                ranked.append((score, record))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return [{**record, "score": round(score, 4)} for score, record in ranked[:top_k]]
