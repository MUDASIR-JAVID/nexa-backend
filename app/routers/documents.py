import os
import shutil
from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException, status
from sqlalchemy.orm import Session

from .. import models, schemas, oauth2
from ..database import get_db
from ..rag.rag_service import index_document, query_room_knowledge

router = APIRouter(
    prefix="/documents",
    tags=["RAG & Documents"]
)

UPLOAD_DIR = "uploaded_files"
os.makedirs(UPLOAD_DIR, exist_ok=True)


# 1. File Upload + ChromaDB Indexing
@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_document(
    room_id: int = Form(...),
    is_approved_for_shadow: bool = Form(False),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    file_path = os.path.join(UPLOAD_DIR, f"room_{room_id}_{file.filename}")
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    # PostgreSQL mein record save karo
    new_doc = models.Document(
        room_id=room_id,
        uploaded_by=current_user.id,
        file_name=file.filename,
        file_path=file_path,
        is_approved_for_shadow=is_approved_for_shadow
    )
    db.add(new_doc)
    db.commit()
    db.refresh(new_doc)

    # ChromaDB mein index karo
    chunks_count = index_document(
        doc_id=new_doc.id,
        room_id=room_id,
        uploaded_by=current_user.id,
        file_path=file_path,
        is_approved_for_shadow=is_approved_for_shadow
    )

    return {
        "message": "Document upload aur RAG mein index ho gaya!",
        "document_id": new_doc.id,
        "chunks_indexed": chunks_count
    }


# 2. RAG Search Test Endpoint
@router.get("/search/{room_id}")
def search_documents(
    room_id: int,
    query: str,
    current_user: models.User = Depends(oauth2.get_current_user),
):
    results = query_room_knowledge(room_id=room_id, query_text=query)
    return {"room_id": room_id, "query": query, "matched_chunks": results}