import os
from typing import List

import chromadb
from docx import Document as DocxDocument
from pypdf import PdfReader

# Local persistent ChromaDB (data 'chroma_db' folder mein save hoga)
chroma_client = chromadb.PersistentClient(path="./chroma_db")
collection = chroma_client.get_or_create_collection(name="nexa_documents")


def extract_text_from_file(file_path: str) -> str:
    """PDF, DOCX ya plain text file se text nikalna"""
    ext = os.path.splitext(file_path)[1].lower()

    if ext == ".pdf":
        reader = PdfReader(file_path)
        parts = [(page.extract_text() or "") for page in reader.pages]
        return "\n".join(parts)

    if ext == ".docx":
        doc = DocxDocument(file_path)
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells)
                if row_text.strip():
                    parts.append(row_text)
        return "\n".join(parts)

    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> List[str]:
    """Text ko chhote overlapping chunks mein todna taake search accurate ho"""
    cleaned = (text or "").strip()
    if not cleaned:
        return []

    chunks = []
    start = 0
    step = max(chunk_size - overlap, 1)
    while start < len(cleaned):
        end = start + chunk_size
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        start += step
    return chunks


def index_raw_text(
    source_id: str,
    room_id: int,
    uploaded_by: int,
    text: str,
    source_type: str = "chat_media",
    file_name: str = "",
    is_approved_for_shadow: bool = False,
) -> int:
    """Transcript, image OCR ya document text ko ChromaDB mein upsert karna"""
    chunks = chunk_text(text)
    if not chunks:
        return 0

    label = file_name.strip() or source_id
    ids = [f"{source_type}_{source_id}_chunk_{i}" for i in range(len(chunks))]
    documents = [f"[{label}]\n{chunk}" for chunk in chunks]
    metadatas = [
        {
            "source_id": str(source_id),
            "room_id": int(room_id),
            "uploaded_by": int(uploaded_by),
            "source_type": str(source_type),
            "file_name": str(file_name or ""),
            "is_approved_for_shadow": bool(is_approved_for_shadow),
        }
        for _ in chunks
    ]

    collection.upsert(documents=documents, metadatas=metadatas, ids=ids)
    return len(chunks)


def index_document(
    doc_id: int,
    room_id: int,
    uploaded_by: int,
    file_path: str,
    is_approved_for_shadow: bool,
) -> int:
    """File ko read karke ChromaDB mein save karna (documents.py compatible)"""
    text = extract_text_from_file(file_path)
    chunks = chunk_text(text)
    if not chunks:
        return 0

    file_name = os.path.basename(file_path)
    ids = [f"doc_{doc_id}_chunk_{i}" for i in range(len(chunks))]
    metadatas = [
        {
            "doc_id": int(doc_id),
            "room_id": int(room_id),
            "uploaded_by": int(uploaded_by),
            "source_type": "document",
            "file_name": file_name,
            "is_approved_for_shadow": bool(is_approved_for_shadow),
        }
        for _ in chunks
    ]

    collection.upsert(documents=chunks, metadatas=metadatas, ids=ids)
    return len(chunks)


def query_room_knowledge(
    room_id: int,
    query_text: str,
    top_k: int = 3,
    approved_for_shadow_only: bool = False,
) -> List[str]:
    """Room ke docs aur ingested chat media se context nikalna (optional Shadow privacy filter ke saath)."""
    if approved_for_shadow_only:
        where_filter = {
            "$and": [
                {"room_id": int(room_id)},
                {"is_approved_for_shadow": True},
            ]
        }
    else:
        where_filter = {"room_id": int(room_id)}

    results = collection.query(
        query_texts=[query_text],
        n_results=top_k,
        where=where_filter,
    )
    docs = results.get("documents") or []
    return docs[0] if docs else []
