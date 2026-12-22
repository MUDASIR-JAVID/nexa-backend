import chromadb
from pypdf import PdfReader
from typing import List

# Local persistent ChromaDB (data 'chroma_db' folder mein save hoga)
chroma_client = chromadb.PersistentClient(path="./chroma_db")
collection = chroma_client.get_or_create_collection(name="nexa_documents")


def extract_text_from_file(file_path: str) -> str:
    """PDF ya TXT file se text nikalna"""
    if file_path.lower().endswith(".pdf"):
        reader = PdfReader(file_path)
        text = ""
        for page in reader.pages:
            text += (page.extract_text() or "") + "\n"
        return text
    else:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> List[str]:
    """Text ko chhote chunks mein todna taake search accurate ho"""
    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end])
        start += chunk_size - overlap
    return chunks


def index_document(
    doc_id: int,
    room_id: int,
    uploaded_by: int,
    file_path: str,
    is_approved_for_shadow: bool,
):
    """File ko read karke ChromaDB mein save karna"""
    text = extract_text_from_file(file_path)
    if not text.strip():
        return 0

    chunks = chunk_text(text)
    ids = [f"doc_{doc_id}_chunk_{i}" for i in range(len(chunks))]
    metadatas = [
        {
            "doc_id": doc_id,
            "room_id": room_id,
            "uploaded_by": uploaded_by,
            "is_approved_for_shadow": is_approved_for_shadow,
        }
        for _ in chunks
    ]

    collection.add(documents=chunks, metadatas=metadatas, ids=ids)
    return len(chunks)


def query_room_knowledge(room_id: int, query_text: str, top_k: int = 3) -> List[str]:
    """Sirf us specific room ke documents se relevant context nikalna"""
    results = collection.query(
        query_texts=[query_text], n_results=top_k, where={"room_id": room_id}
    )
    return results["documents"][0] if results["documents"] else []
