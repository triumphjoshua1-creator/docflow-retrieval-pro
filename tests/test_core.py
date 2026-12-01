from app.core import chunk_text, sha256_bytes


def test_chunk_text_empty():
    assert chunk_text("") == []


def test_chunk_text_overlap_and_content():
    text = ("A" * 700) + ("B" * 700)
    chunks = chunk_text(text, size=400, overlap=80)
    assert len(chunks) >= 3
    assert all(chunks)
    assert chunks[0][:10] == "A" * 10


def test_sha256_is_stable():
    assert sha256_bytes(b"docflow") == sha256_bytes(b"docflow")
    assert sha256_bytes(b"docflow") != sha256_bytes(b"other")
