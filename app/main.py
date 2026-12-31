from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import os
from fastapi.staticfiles import StaticFiles

from fastapi import Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session
from .database import get_db

from .routers import user, auth, status, groups, chat, documents

app = FastAPI(
    title="Nexa API",
    description="Next-generation social network with Multi-Agent Swarm & Runtime RAG",
    version="1.0.0",
)

origins = [
    origin.strip()
    for origin in os.getenv(
        "ALLOWED_ORIGINS",
        "http://127.0.0.1:5500,http://localhost:5500,http://127.0.0.1:8000,http://localhost:8000",
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
os.makedirs("uploaded_files", exist_ok=True)
app.mount("/media", StaticFiles(directory="uploaded_files"), name="media")

# Active Routers
app.include_router(auth.router)
app.include_router(user.router)
app.include_router(status.router)
app.include_router(groups.router)
app.include_router(chat.router)
app.include_router(documents.router)

# Aage chal kar yahan naye routers add honge:
# app.include_router(status.router)
# app.include_router(groups.router)
# app.include_router(chat.router)


@app.get("/")
def root():
    return {"message": "Welcome to Nexa API - Server is running!"}


@app.get("/health", tags=["Health"])
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection failed",
        )
