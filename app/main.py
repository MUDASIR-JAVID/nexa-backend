from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import os
from fastapi.staticfiles import StaticFiles

from .routers import user, auth, status, groups, chat, documents

app = FastAPI(
    title="Nexa API",
    description="Next-generation social network with Multi-Agent Swarm & Runtime RAG",
    version="1.0.0",
)

origins = ["*"]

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
