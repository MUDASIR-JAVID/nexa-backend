import re
import traceback
from datetime import datetime
from typing import Dict, List, Optional

from groq import Groq

from .. import models
from ..config import settings
from ..database import SessionLocal
from ..rag.rag_service import query_room_knowledge

_ROMAN_URDU_MARKERS = {
    "kya",
    "hai",
    "hain",
    "kaha",
    "batao",
    "bata",
    "mujhe",
    "aaj",
    "baat",
    "hui",
    "karo",
    "wala",
    "sab",
    "ne",
    "ka",
    "ki",
    "ke",
    "mein",
    "nahi",
    "tha",
    "thi",
    "mera",
    "mere",
    "meri",
    "tum",
    "ham",
    "hum",
    "aur",
    "yaar",
    "bhai",
    "chahiye",
    "raha",
    "rahi",
    "gaya",
    "gayi",
    "bheja",
}

_NON_SENDER_WORDS = {
    "me",
    "us",
    "everyone",
    "all",
    "sab",
    "room",
    "chat",
    "group",
    "today",
    "aaj",
    "this",
    "the",
    "conversation",
    "discussion",
    "meeting",
    "messages",
    "message",
    "msg",
    "msgs",
    "summary",
    "recap",
    "file",
    "files",
    "pdf",
    "doc",
    "docx",
    "audio",
    "voice",
    "image",
    "document",
    "documents",
    "kis",
    "kisi",
    "main",
    "hum",
    "ham",
    "tum",
    "aap",
    "ap",
    "un",
    "unhon",
    "koi",
    "yeh",
    "ye",
    "woh",
    "wo",
    "is",
    "jis",
    "anyone",
    "someone",
    "nobody",
    "user",
    "users",
    "here",
    "last",
    "recent",
    "latest",
}

_MEDIA_KEYWORDS = {
    "file",
    "files",
    "pdf",
    "doc",
    "docx",
    "document",
    "documents",
    "image",
    "photo",
    "screenshot",
    "certificate",
    "audio",
    "voice",
    "note",
    "notes",
    "bill",
    "receipt",
    "upload",
    "uploaded",
}

MAX_CONTEXT_CHARS = 9000


def _strip_recap_mention(text: str) -> str:
    return re.sub(r"(?:^|\s)@recap\b", "", text or "", flags=re.IGNORECASE).strip()


def _is_recap_command(text: str) -> bool:
    return bool(re.match(r"^\s*@recap\b", text or "", flags=re.IGNORECASE))


def _format_timestamp(ts) -> str:
    if isinstance(ts, datetime):
        return ts.strftime("%Y-%m-%d %H:%M")
    if isinstance(ts, str) and ts.strip():
        return ts.strip()[:16].replace("T", " ")
    return ""


def _detect_script_instruction(query_text: str, messages: List[Dict]) -> str:
    sample = _strip_recap_mention(query_text)
    if not sample and messages:
        # Agar user ne sirf "@Recap" likha ho to chat messages ki script match karo
        sample = " ".join(m.get("content", "") for m in messages[-10:])

    if re.search(r"[\u0600-\u06FF]", sample):
        return "Reply ONLY in Urdu script (Nastaliq-friendly Urdu). Do not switch to English sentences."

    words = set(re.findall(r"[a-zA-Z]+", sample.lower()))
    if words & _ROMAN_URDU_MARKERS:
        return "Reply ONLY in Roman English/Urdu using Latin letters. Do NOT use Urdu script or Hindi Devanagari."

    return "Reply in clear, concise English using Latin letters."


def _normalize_client_messages(
    client_messages: Optional[List[Dict]], limit: int
) -> List[Dict]:
    if not client_messages:
        return []

    normalized: List[Dict] = []
    for item in client_messages:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "").strip()
        if not content or _is_recap_command(content):
            continue

        sender = (
            item.get("sender")
            or item.get("sender_name")
            or item.get("username")
            or item.get("agent_name")
            or (
                f"User {item['sender_id']}"
                if item.get("sender_id") is not None
                else None
            )
            or "Unknown"
        )
        normalized.append(
            {
                "id": item.get("id"),
                "sender": str(sender).strip(),
                "sender_type": str(item.get("sender_type") or "user"),
                "content": content,
                "timestamp": _format_timestamp(item.get("created_at")),
            }
        )

    return normalized[-limit:]


def _fetch_db_pending_messages(room_id: int, limit: int) -> List[Dict]:
    db = SessionLocal()
    try:
        rows = (
            db.query(models.Message, models.User)
            .outerjoin(models.User, models.Message.sender_id == models.User.id)
            .filter(models.Message.room_id == int(room_id))
            .order_by(models.Message.created_at.desc(), models.Message.id.desc())
            .limit(limit * 2)
            .all()
        )
        rows.reverse()

        results: List[Dict] = []
        for msg, user in rows:
            content = str(msg.content or "").strip()
            if not content or msg.agent_name == "@Recap" or _is_recap_command(content):
                continue

            if msg.sender_type in ("agent", "shadow"):
                sender = msg.agent_name or msg.sender_type.title()
            else:
                username = getattr(user, "username", None) if user else None
                sender = username or (
                    f"User {msg.sender_id}" if msg.sender_id is not None else "Unknown"
                )

            results.append(
                {
                    "id": msg.id,
                    "sender": str(sender).strip(),
                    "sender_type": str(msg.sender_type or "user"),
                    "content": content,
                    "timestamp": _format_timestamp(msg.created_at),
                }
            )
        return results[-limit:]
    finally:
        db.close()


def _merge_messages(
    db_msgs: List[Dict], client_msgs: List[Dict], limit: int
) -> List[Dict]:
    merged: List[Dict] = []
    seen = set()

    for m in client_msgs + db_msgs:
        msg_id = m.get("id")
        if msg_id is not None:
            key = ("id", str(msg_id))
        else:
            key = ("sig", m["sender"].lower(), m["content"].lower()[:180])

        if key in seen:
            continue
        seen.add(key)
        merged.append(m)

    return merged[-limit:]


def _detect_target_sender(
    clean_query: str,
    available_senders: List[str],
    explicit_sender: Optional[str] = None,
) -> Optional[str]:
    if explicit_sender and explicit_sender.strip():
        return explicit_sender.strip()

    if not clean_query:
        return None

    lowered = clean_query.lower()

    # 1. Pehle actual room senders ke saath match karo (longest name first)
    for name in sorted(available_senders, key=len, reverse=True):
        candidate = name.strip()
        if len(candidate) < 2 or candidate.lower() in _NON_SENDER_WORDS:
            continue
        pattern = r"(?:^|[\s@])" + re.escape(candidate.lower()) + r"(?:$|[\s,?.!:])"
        if re.search(pattern, lowered):
            return candidate

    # 2. Explicit Roman Urdu / English sender phrasing fallback
    patterns = [
        r"\bwhat\s+did\s+([A-Za-z][A-Za-z0-9_.\- ]{1,30}?)\s+(?:say|write|send|ask|mention|reply)\b",
        r"\b([A-Za-z][A-Za-z0-9_.\-]{1,24})\s+ne\b",
        r"\b(?:from|by|of)\s+([A-Za-z][A-Za-z0-9_.\-]{1,24})\b",
    ]
    for pat in patterns:
        match = re.search(pat, clean_query, flags=re.IGNORECASE)
        if match:
            candidate = match.group(1).strip()
            if candidate.lower() not in _NON_SENDER_WORDS:
                return candidate

    return None


def _build_transcript(messages: List[Dict]) -> str:
    lines: List[str] = []
    total_chars = 0

    # Latest messages ko priority dete hue MAX_CONTEXT_CHARS ke andar rakho
    for m in reversed(messages):
        ts = f" | {m['timestamp']}" if m.get("timestamp") else ""
        line = f"[{m['sender']}{ts}]: {m['content']}"
        if total_chars + len(line) + 1 > MAX_CONTEXT_CHARS and lines:
            break
        lines.append(line)
        total_chars += len(line) + 1

    lines.reverse()
    return "\n".join(lines)


def _should_fetch_rag(clean_query: str, msg_count: int) -> bool:
    if msg_count < 3:
        return True
    words = set(re.findall(r"[a-zA-Z]+", clean_query.lower()))
    return bool(words & _MEDIA_KEYWORDS)


def run_recap_agent(
    room_id: int,
    query_text: str = "@Recap",
    client_messages: Optional[List[Dict]] = None,
    target_sender: Optional[str] = None,
    limit: int = 40,
    include_rag_context: bool = True,
) -> Dict:
    """Room chat ya specific sender ke messages ki short summary banata hai."""
    safe_limit = max(1, min(int(limit or 40), 100))
    clean_query = _strip_recap_mention(query_text)

    client_msgs = _normalize_client_messages(client_messages, safe_limit)
    db_msgs = _fetch_db_pending_messages(room_id, safe_limit)

    if client_msgs and db_msgs:
        source = "hybrid"
    elif client_msgs:
        source = "client_history"
    elif db_msgs:
        source = "db_pending"
    else:
        source = "empty"

    all_messages = _merge_messages(db_msgs, client_msgs, safe_limit)
    available_senders = sorted({m["sender"] for m in all_messages if m.get("sender")})

    detected_sender = _detect_target_sender(
        clean_query, available_senders, explicit_sender=target_sender
    )

    if detected_sender:
        target_low = detected_sender.lower()
        selected = [
            m
            for m in all_messages
            if target_low == m["sender"].lower() or target_low in m["sender"].lower()
        ]
    else:
        selected = all_messages

    rag_chunks: List[str] = []
    if (
        include_rag_context
        and not detected_sender
        and _should_fetch_rag(clean_query, len(selected))
    ):
        try:
            rag_query = (
                clean_query or "summary of uploaded files images and voice notes"
            )
            rag_chunks = query_room_knowledge(
                room_id=int(room_id), query_text=rag_query, top_k=3
            )
        except Exception as e:
            print(f"[Recap] RAG context lookup skipped for room={room_id}: {e}")

    script_rule = _detect_script_instruction(query_text, all_messages)

    if detected_sender and not selected:
        senders_hint = ", ".join(available_senders) if available_senders else "koi nahi"
        return {
            "agent_name": "@Recap",
            "response": (
                f"'{detected_sender}' ke messages available chat history mein nahi mile. "
                f"Maujood senders: {senders_hint}."
            ),
            "messages_analyzed": 0,
            "target_sender": detected_sender,
            "source": source,
            "available_senders": available_senders,
        }

    if not selected and not rag_chunks:
        return {
            "agent_name": "@Recap",
            "response": (
                "Is room mein abhi summarize karne ke liye koi pending messages ya "
                "indexed files nahi mili. (Store-and-Forward ki wajah se delivered messages "
                "cloud DB se delete ho jate hain — full history ke liye client 'messages' bhejein.)"
            ),
            "messages_analyzed": 0,
            "target_sender": detected_sender,
            "source": "empty",
            "available_senders": available_senders,
        }

    if not selected and rag_chunks:
        source = "rag_only"

    transcript = (
        _build_transcript(selected) if selected else "(No pending chat messages.)"
    )
    rag_block = (
        "\n\n".join(rag_chunks)[:3000] if rag_chunks else "(No indexed media context.)"
    )
    focus_line = (
        f"Focus ONLY on what '{detected_sender}' said/shared."
        if detected_sender
        else "Summarize the whole conversation, key decisions, and any action items/deadlines."
    )

    try:
        client = Groq(api_key=settings.groq_api_key)
        completion = client.chat.completions.create(
            model=settings.groq_summary_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are Nexa's @Recap Agent. Summarize chat conversations strictly "
                        "from the provided messages and indexed media context. Never invent "
                        "names, dates, or decisions. Format cleanly with 3 to 5 short bullet "
                        "points (plus a brief 'Action Items' bullet if present). Keep chat "
                        "messages clearly distinct from indexed media context.\n"
                        f"{script_rule}"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"User request: {clean_query or 'Give a recap'}\n"
                        f"Scope: {focus_line}\n\n"
                        f"Chat Messages ({len(selected)}):\n{transcript}\n\n"
                        f"Indexed Room Media/Docs Context:\n{rag_block}"
                    ),
                },
            ],
            temperature=0.2,
            max_tokens=450,
        )
        summary = (completion.choices[0].message.content or "").strip()
        if not summary:
            summary = "Summary generate nahi ho saki, dobara try karein."
    except Exception as e:
        print(f"[Recap ERROR] room={room_id}: {e}")
        traceback.print_exc()
        summary = f"Recap generate karte waqt error aaya: {e}"

    return {
        "agent_name": "@Recap",
        "response": summary,
        "messages_analyzed": len(selected),
        "target_sender": detected_sender,
        "source": source,
        "available_senders": available_senders,
    }
