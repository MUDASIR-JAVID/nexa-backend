import asyncio
import base64
import mimetypes
import os
import traceback
from datetime import datetime, timezone
from typing import Awaitable, Callable, Dict, Optional

from groq import Groq

from .. import models
from ..config import settings
from ..database import SessionLocal
from ..rag.rag_service import extract_text_from_file, index_raw_text

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".webm", ".flac"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
DOC_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".csv"}

ALLOWED_EXTENSIONS = AUDIO_EXTENSIONS | IMAGE_EXTENSIONS | DOC_EXTENSIONS
MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB

_IMAGE_MIME_FALLBACKS = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

BroadcastFn = Callable[[int, dict], Awaitable[None]]


def detect_media_category(filename: str) -> Optional[str]:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in DOC_EXTENSIONS:
        return "document"
    return None


def _coerce_llm_text(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text", ""))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(p for p in parts if p).strip()
    return str(content or "").strip()


def _summarize_with_groq(text: str, heading: str) -> str:
    cleaned = (text or "").strip()
    if not cleaned:
        return ""

    snippet = cleaned[:4500]
    try:
        client = Groq(api_key=settings.groq_api_key)
        completion = client.chat.completions.create(
            model=settings.groq_summary_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are Nexa's Ingestion Agent. Give 2 to 3 very short bullet points "
                        "summarizing the uploaded content. Match the input's language/script. "
                        "Do not invent facts."
                    ),
                },
                {
                    "role": "user",
                    "content": f"File: {heading}\n\nContent:\n{snippet}",
                },
            ],
            temperature=0.2,
            max_tokens=220,
        )
        summary = (completion.choices[0].message.content or "").strip()
        if summary:
            return summary
    except Exception as e:
        print(f"[Ingestion] Groq summary fallback for '{heading}': {e}")

    preview = cleaned[:320]
    return f"{preview}..." if len(cleaned) > 320 else preview


def _transcribe_audio_with_groq(file_path: str, original_name: str) -> str:
    client = Groq(api_key=settings.groq_api_key)
    with open(file_path, "rb") as audio_file:
        audio_bytes = audio_file.read()

    result = client.audio.transcriptions.create(
        file=(original_name, audio_bytes),
        model=settings.groq_whisper_model,
        response_format="text",
    )
    if isinstance(result, str):
        return result.strip()
    return str(getattr(result, "text", result) or "").strip()


def _analyze_image_with_gemini(file_path: str, original_name: str) -> Dict:
    api_key = (settings.gemini_api_key or settings.google_api_key or "").strip()
    if not api_key:
        return {
            "ok": False,
            "text": (
                "Gemini API key (.env mein GEMINI_API_KEY) abhi set nahi hai, "
                "is liye image analysis skip kiya gaya."
            ),
        }

    # Lazy import taake server startup lightweight rahe
    from langchain_core.messages import HumanMessage
    from langchain_google_genai import ChatGoogleGenerativeAI

    ext = os.path.splitext(file_path)[1].lower()
    mime_type, _ = mimetypes.guess_type(file_path)
    if not mime_type or not mime_type.startswith("image/"):
        mime_type = _IMAGE_MIME_FALLBACKS.get(ext, "image/jpeg")

    with open(file_path, "rb") as img_file:
        img_b64 = base64.b64encode(img_file.read()).decode("utf-8")

    llm = ChatGoogleGenerativeAI(
        model=settings.gemini_vision_model,
        google_api_key=api_key,
    )
    prompt = (
        f"Analyze this uploaded image ('{original_name}') for a team chat app. "
        "Extract any readable text (OCR), code errors, bill/receipt amounts, or main "
        "visual details concisely in clear bullet points. Keep it factual and brief."
    )
    message = HumanMessage(
        content=[
            {"type": "text", "text": prompt},
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{img_b64}"},
            },
        ]
    )
    response = llm.invoke([message])
    text = _coerce_llm_text(response.content)
    return {"ok": bool(text), "text": text}


def _save_ingestion_message_sync(
    room_id: int,
    content: str,
    ingestion_meta: dict,
) -> dict:
    """Fresh SQLAlchemy session ke saath @Ingestion reply DB mein save karna"""
    db = SessionLocal()
    try:
        msg = models.Message(
            room_id=room_id,
            sender_id=None,
            sender_type="agent",
            agent_name="@Ingestion",
            content=content,
            message_type="text",
        )
        db.add(msg)
        db.flush()

        members = (
            db.query(models.RoomMember)
            .filter(models.RoomMember.room_id == room_id)
            .all()
        )
        for member in members:
            db.add(
                models.PendingDelivery(
                    message_id=msg.id,
                    user_id=member.user_id,
                )
            )
        db.commit()
        db.refresh(msg)

        return {
            "type": "message",
            "id": msg.id,
            "room_id": msg.room_id,
            "sender_id": None,
            "sender_type": "agent",
            "agent_name": msg.agent_name,
            "content": msg.content,
            "message_type": msg.message_type,
            "created_at": (
                msg.created_at.isoformat()
                if msg.created_at
                else datetime.now(timezone.utc).isoformat()
            ),
            "ingestion_meta": ingestion_meta,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


async def process_uploaded_media(
    room_id: int,
    user_id: int,
    file_path: str,
    original_name: str,
    file_url: str,
    unique_stem: str,
    is_approved_for_shadow: bool,
    broadcast_fn: BroadcastFn,
) -> None:
    """Background task: audio/image/document process + ChromaDB index + WS broadcast"""
    category = detect_media_category(original_name)
    if not category:
        return

    chunks_indexed = 0
    try:
        if category == "audio":
            transcript = await asyncio.to_thread(
                _transcribe_audio_with_groq, file_path, original_name
            )
            if transcript:
                chunks_indexed = await asyncio.to_thread(
                    index_raw_text,
                    unique_stem,
                    room_id,
                    user_id,
                    transcript,
                    "audio_transcript",
                    original_name,
                    is_approved_for_shadow,
                )
                preview = (
                    transcript[:1200] + "..." if len(transcript) > 1200 else transcript
                )
                card_text = (
                    f"Voice note transcribed ({original_name}) "
                    f"[{chunks_indexed} RAG chunk(s) indexed]:\n{preview}"
                )
            else:
                card_text = (
                    f"Voice note ({original_name}) process hua, "
                    "magar saaf speech detect nahi hui."
                )

        elif category == "image":
            vision = await asyncio.to_thread(
                _analyze_image_with_gemini, file_path, original_name
            )
            if vision["ok"] and vision["text"]:
                chunks_indexed = await asyncio.to_thread(
                    index_raw_text,
                    unique_stem,
                    room_id,
                    user_id,
                    vision["text"],
                    "image_ocr",
                    original_name,
                    is_approved_for_shadow,
                )
                card_text = (
                    f"Image analyzed ({original_name}) "
                    f"[{chunks_indexed} RAG chunk(s) indexed]:\n{vision['text']}"
                )
            else:
                card_text = f"Image uploaded ({original_name}): {vision['text']}"

        else:  # document
            raw_text = await asyncio.to_thread(extract_text_from_file, file_path)
            if raw_text.strip():
                chunks_indexed = await asyncio.to_thread(
                    index_raw_text,
                    unique_stem,
                    room_id,
                    user_id,
                    raw_text,
                    "chat_doc",
                    original_name,
                    is_approved_for_shadow,
                )
                summary = await asyncio.to_thread(
                    _summarize_with_groq, raw_text, original_name
                )
                card_text = (
                    f"Document indexed ({original_name}) "
                    f"[{chunks_indexed} RAG chunk(s)]:\n{summary}"
                )
            else:
                card_text = (
                    f"Document ({original_name}) save ho gaya, magar selectable text "
                    "nahi mila (agar scanned PDF hai to image ke taur par bhejein)."
                )

        meta = {
            "category": category,
            "file_name": original_name,
            "file_url": file_url,
            "chunks_indexed": chunks_indexed,
            "is_approved_for_shadow": bool(is_approved_for_shadow),
        }
        payload = await asyncio.to_thread(
            _save_ingestion_message_sync, room_id, card_text, meta
        )
        await broadcast_fn(room_id, payload)
        print(
            f"[Ingestion] Done room_id={room_id} category={category} "
            f"file='{original_name}' chunks={chunks_indexed} "
            f"shadow_approved={bool(is_approved_for_shadow)}"
        )

    except Exception as e:
        print(f"[Ingestion ERROR] room_id={room_id} file='{original_name}': {e}")
        traceback.print_exc()
