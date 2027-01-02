from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq

from ..config import settings
from ..rag.rag_service import query_room_knowledge

llm = ChatGroq(
    api_key=settings.groq_api_key,
    model="openai/gpt-oss-120b",
    temperature=0.7,
)


def get_approved_shadow_context(room_id: int, query: str, top_k: int = 5) -> str:
    """ChromaDB se SIRF wahi chunks uthao jo is_approved_for_shadow=True hon."""
    try:
        docs = query_room_knowledge(
            room_id=int(room_id),
            query_text=query,
            top_k=top_k,
            approved_for_shadow_only=True,
        )
        if not docs:
            return ""
        return "\n---\n".join(docs)
    except Exception as e:
        print(f"[Shadow RAG ERROR] room={room_id}: {e}")
        return ""


def run_shadow_proxy(room_id: int, target_username: str, incoming_message: str) -> str:
    """Offline user ki taraf se smart aur natural Shadow Proxy reply generate karta hai."""
    context = get_approved_shadow_context(room_id, incoming_message)

    system_prompt = (
        f"You are the personal Shadow Proxy AI assistant for '{target_username}', who is currently offline/unavailable. "
        "Reply naturally, casually, and concisely—like a helpful human assistant, NOT a robotic auto-responder.\n"
        "Rules:\n"
        "1. Always acknowledge the specific thing the sender asked about (e.g., if they ask about car keys, mention the car keys in your reply).\n"
        "2. Match the sender's language and tone (if they speak English, reply in English; if Roman Urdu, reply in Roman Urdu).\n"
        "3. If the Approved Context below has the answer, answer directly using it.\n"
        f"4. If the answer is NOT in the context, naturally say that you don't know about that specific thing and only {target_username} would know, and they are currently offline/busy so they will reply when back. NEVER repeat a generic one-liner.\n"
        "5. Never make up private facts.\n\n"
        f"Approved Context:\n{context if context else 'No approved documents found.'}"
    )

    response = llm.invoke(
        [
            SystemMessage(content=system_prompt),
            HumanMessage(content=incoming_message),
        ]
    )
    return response.content
