# DocFlow Retrieval Pro

A practical document intelligence workspace: upload files, extract and chunk content, search across your library, inspect source passages, and manage documents through a web dashboard or REST API.

## Features

- **Browser dashboard** with drag-and-drop upload, search, document management, and library statistics
- **Persistent SQLite storage** for documents and chunks
- **Multi-format ingestion:** PDF, DOCX, TXT, Markdown, CSV, and JSON
- **Duplicate detection** using SHA-256 content hashes
- **Configurable chunking** with overlap
- **Hybrid retrieval** combining TF-IDF relevance and keyword matching
- **Source-aware results** with document name, page/section metadata where available, and chunk IDs
- **Document operations:** list, inspect, delete, reindex, and clear the library
- **REST API** with interactive OpenAPI docs
- **Health and statistics endpoints**
- **Basic automated tests**

> This repository is a development starter. It does not claim external adoption, production deployment, or real-world usage metrics. Search is local and does not call an external LLM or embedding API.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000** for the dashboard and **http://127.0.0.1:8000/docs** for the API docs.

## API quick tour

```bash
# Upload a file
curl -X POST http://127.0.0.1:8000/api/documents \
  -F "file=@./example.pdf"

# Search
curl "http://127.0.0.1:8000/api/search?q=contract%20renewal&top_k=5"

# List documents
curl "http://127.0.0.1:8000/api/documents"

# Library statistics
curl "http://127.0.0.1:8000/api/stats"

# Rebuild the search index
curl -X POST http://127.0.0.1:8000/api/reindex
```

## Configuration

Environment variables:

| Variable | Default | Purpose |
|---|---:|---|
| `DOCFLOW_DATA_DIR` | `./data` | Upload and SQLite storage directory |
| `DOCFLOW_CHUNK_SIZE` | `1000` | Chunk size in characters |
| `DOCFLOW_CHUNK_OVERLAP` | `160` | Overlap between chunks |
| `DOCFLOW_MAX_UPLOAD_MB` | `25` | Maximum upload size |

## Project layout

```text
docflow-retrieval-pro/
├── app/
│   ├── main.py
│   └── static/
│       └── index.html
├── data/
├── tests/
│   └── test_core.py
├── .env.example
├── .gitignore
└── requirements.txt
```

## Roadmap

- Optional semantic embeddings and vector database adapters
- Background ingestion jobs for large libraries
- Authentication and role-based access
- OCR for scanned PDFs and images
- LLM-powered summaries and question answering with citations
- Cloud object storage and deployment configuration

## Security notes

This starter is intended for local development. Before exposing it publicly, add authentication, rate limits, malware scanning, stricter file validation, storage quotas, and a production database. Uploaded documents may contain sensitive information; do not upload confidential material to an untrusted deployment.

## License

MIT
