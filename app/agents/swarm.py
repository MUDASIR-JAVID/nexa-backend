import re
from typing import Literal, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from langgraph.graph import END, StateGraph

from ..config import settings
from ..rag.rag_service import query_room_knowledge

# Groq LLM initialize karo (low temperature = zyada consistent script matching)
llm = ChatGroq(
    model="openai/gpt-oss-120b",
    groq_api_key=settings.groq_api_key,
    temperature=0.2,
)

# Regex patterns for script detection and validation
MENTION_RE = re.compile(r"@(?:developer|planner|researcher)\b", re.IGNORECASE)
CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`]*`")
URL_RE = re.compile(r"https?://\S+")
DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
ARABIC_URDU_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
LATIN_ALPHA_RE = re.compile(r"[A-Za-z]")
EXPLICIT_NON_LATIN_REQUEST_RE = re.compile(
    r"\b(translate|translation|devanagari|nastaliq|arabic script|hindi script|urdu script|in hindi|in urdu)\b",
    re.IGNORECASE,
)

STRICT_LANGUAGE_RULE = """
### STRICT LANGUAGE & SCRIPT MATCHING RULE (HIGHEST PRIORITY)
Detect the language and writing script of the user's message and reply strictly in that EXACT SAME language and script.

Mandatory rules:
1. **Pure English (Latin script):** Reply strictly in clear English. Do NOT mix Urdu or Hindi words.
2. **Roman Urdu / Roman Hindi (Urdu or Hindi words written in Latin letters like "mein", "kya", "kar do", "btao", "bna do", "hai", "nahi", "mera", "kaise"):** Reply strictly in natural Roman Urdu / Roman Hindi using ONLY Latin letters (A-Z, a-z).
   - Do NOT switch to Devanagari script (हिंदी) or Urdu/Arabic script (اردو).
3. **Urdu / Arabic / Persian / Pashto script:** Reply strictly in that exact same language and script. Do NOT switch to Devanagari or Roman Urdu/English.
4. **Hindi Devanagari script:** Reply strictly in Hindi Devanagari script. Do NOT switch to Urdu/Arabic script or Roman Hindi.
5. **Any other language/script (e.g., German, French, Spanish, Chinese, etc.):** Reply strictly in that exact same language and script.
6. **RAG / Document context rule:** Even if the Room Documents Context is written in another language or script, write your answer in the user's language and script (only quote short exact terms if needed).
7. **Code & technical exception:** Keep code blocks, terminal commands, file paths, library/API names, variable names, and exact error messages in standard English/code syntax. Keep all surrounding explanation strictly in the user's language and script.
8. **Explicit translation exception:** Only switch to a different language or script if the user explicitly asks you to translate or reply in that specific language/script.

Examples:
- User: "Fix this Python syntax error" -> Pure English reply.
- User: "python code mein syntax error fix kar do" -> Roman Urdu reply using ONLY Latin letters (e.g., "Zaroor! Apna Python code aur error message yahan paste kar dein, main syntax error theek kar dunga."). Do NOT use Devanagari or Urdu script.
- User: "is week ke backend tasks ka schedule bana do" -> Roman Urdu reply using ONLY Latin letters.
- User: "pdf ke mutabiq total budget kitna hai" -> Roman Urdu reply using ONLY Latin letters.
- User: "اس ہفتے کا شیڈول بنا دو" -> Urdu script reply.
- User: "इस हफ्ते का शेड्यूल बना दो" -> Hindi Devanagari script reply.
- User: "Explain how JWT works" -> Pure English reply.
- User: "JWT kaise kaam karta hai?" -> Roman Urdu reply using ONLY Latin letters.
""".strip()


def _strip_mentions(text: str) -> str:
    return MENTION_RE.sub("", text or "").strip()


def _strip_code_and_urls(text: str) -> str:
    cleaned = CODE_BLOCK_RE.sub(" ", text or "")
    cleaned = INLINE_CODE_RE.sub(" ", cleaned)
    cleaned = URL_RE.sub(" ", cleaned)
    return cleaned


def _detect_script(text: str) -> str:
    sample = _strip_code_and_urls(text)
    dev_count = len(DEVANAGARI_RE.findall(sample))
    urdu_count = len(ARABIC_URDU_RE.findall(sample))
    latin_count = len(LATIN_ALPHA_RE.findall(sample))
    total = dev_count + urdu_count + latin_count

    if total == 0:
        return "other"
    if dev_count >= 2 and dev_count > urdu_count and (dev_count / total) >= 0.35:
        return "devanagari"
    if urdu_count >= 2 and urdu_count > dev_count and (urdu_count / total) >= 0.35:
        return "arabic_urdu"
    if latin_count > 0:
        return "latin"
    return "other"


def _build_script_lock(script_type: str, user_query: str) -> str:
    if EXPLICIT_NON_LATIN_REQUEST_RE.search(user_query or ""):
        return (
            "Active script lock: The user may have explicitly asked for a specific language/script "
            "or translation. Follow that explicit request strictly; otherwise match the user's message language and script."
        )

    if script_type == "latin":
        return (
            "Active script lock: The user's message uses LATIN letters (A-Z, a-z). "
            "Write your entire explanation using ONLY Latin letters. "
            "If the user wrote pure English, reply in pure English. "
            "If the user wrote Roman Urdu / Roman Hindi, reply in Roman Urdu / Roman Hindi (Latin letters ONLY). "
            "If the user wrote another Latin-script language (like German, Spanish, or French), reply in that exact language. "
            "Do NOT output Devanagari or Urdu/Arabic characters."
        )
    if script_type == "devanagari":
        return (
            "Active script lock: The user's message uses DEVANAGARI script (Hindi). "
            "Reply strictly in Hindi using Devanagari script. Do NOT switch to Urdu/Arabic script or Roman Hindi."
        )
    if script_type == "arabic_urdu":
        return (
            "Active script lock: The user's message uses ARABIC/PERSO-ARABIC script (e.g., Urdu, Arabic, Persian, or Pashto). "
            "Reply strictly in that exact same language and script. Do NOT switch to Devanagari or Latin/Roman script."
        )
    return "Active script lock: Match the exact language and writing script of the user's message."


def _script_violated(response: str, script_type: str, user_query: str) -> bool:
    if EXPLICIT_NON_LATIN_REQUEST_RE.search(user_query or ""):
        return False

    checked = _strip_code_and_urls(response)
    dev_count = len(DEVANAGARI_RE.findall(checked))
    urdu_count = len(ARABIC_URDU_RE.findall(checked))
    latin_count = len(LATIN_ALPHA_RE.findall(checked))

    if script_type == "latin":
        return dev_count >= 2 or urdu_count >= 2
    if script_type == "devanagari":
        return urdu_count >= 2 or (dev_count == 0 and latin_count >= 15)
    if script_type == "arabic_urdu":
        return dev_count >= 2 or (urdu_count == 0 and latin_count >= 15)
    return False


def _enforce_script_rewrite(
    original_response: str, script_type: str, user_query: str
) -> str:
    target_instruction = _build_script_lock(script_type, user_query)
    rewrite_system = (
        "You are a strict script-and-language editor. "
        "Rewrite the draft reply to match the exact language and script of the user's message "
        "without changing any meaning, facts, or code blocks.\n\n"
        f"{target_instruction}"
    )
    rewrite_user = (
        f"User message:\n{user_query}\n\n"
        f"Draft reply to rewrite:\n{original_response}"
    )
    try:
        rewritten = llm.invoke(
            [SystemMessage(content=rewrite_system), HumanMessage(content=rewrite_user)]
        )
        return (rewritten.content or original_response).strip()
    except Exception as e:
        print(f"[SwarmScriptGuard] Rewrite failed: {e}")
        return original_response


# 1. Swarm ka State (Har node ke beech yahi data pass hoga)
class SwarmState(TypedDict):
    room_id: int
    user_query: str
    clean_query: str
    script_type: str
    rag_context: str
    target_agent: str
    final_response: str


# 2. Router / Supervisor Node (RAG context nikalega aur agent choose karega)
def supervisor_node(state: SwarmState) -> SwarmState:
    raw_query = state["user_query"]
    clean_query = _strip_mentions(raw_query) or raw_query
    script_type = _detect_script(clean_query)
    room_id = state["room_id"]

    # ChromaDB se clean query par relevant document chunks nikalo
    chunks = query_room_knowledge(room_id=room_id, query_text=clean_query, top_k=15)
    context = (
        "\n---\n".join(chunks)
        if chunks
        else "No uploaded documents found for this room."
    )

    # Decide karo kis agent ko bhejna hai
    q_lower = raw_query.lower()
    if re.search(r"@developer\b", q_lower):
        agent = "@Developer"
    elif re.search(r"@planner\b", q_lower):
        agent = "@Planner"
    else:
        agent = "@Researcher"

    return {
        **state,
        "clean_query": clean_query,
        "script_type": script_type,
        "rag_context": context,
        "target_agent": agent,
    }


def _invoke_agent(role_prompt: str, state: SwarmState) -> str:
    clean_query = state["clean_query"]
    script_type = state["script_type"]
    script_lock = _build_script_lock(script_type, clean_query)

    system_prompt = (
        f"{role_prompt}\n\n"
        f"Room Documents Context:\n{state['rag_context']}\n\n"
        f"{STRICT_LANGUAGE_RULE}\n\n"
        f"{script_lock}"
    )

    res = llm.invoke(
        [SystemMessage(content=system_prompt), HumanMessage(content=clean_query)]
    )
    reply = (res.content or "").strip()

    # Agar LLM galti se galat script output kar de to 1 auto-rewrite pass chalao
    if _script_violated(reply, script_type, clean_query):
        print(
            f"[SwarmScriptGuard] Wrong script detected for expected={script_type}; rewriting..."
        )
        reply = _enforce_script_rewrite(reply, script_type, clean_query)

    return reply


# 3. Specialized Agent Nodes
def researcher_node(state: SwarmState) -> SwarmState:
    role_prompt = (
        "You are Nexa's @Researcher agent. Give accurate, concise, well-grounded answers "
        "using the room's uploaded documents and reliable knowledge. "
        "If the context says no uploaded documents were found and the question requires a specific document, "
        "state that clearly instead of making up facts."
    )
    return {**state, "final_response": _invoke_agent(role_prompt, state)}


def developer_node(state: SwarmState) -> SwarmState:
    role_prompt = (
        "You are Nexa's @Developer agent. Write clean, practical code, debug errors, "
        "and explain technical architecture clearly."
    )
    return {**state, "final_response": _invoke_agent(role_prompt, state)}


def planner_node(state: SwarmState) -> SwarmState:
    role_prompt = (
        "You are Nexa's @Planner agent. Break projects and goals into clear tasks, "
        "milestones, priorities, and realistic timelines."
    )
    return {**state, "final_response": _invoke_agent(role_prompt, state)}


# 4. Conditional Routing Function
def route_to_agent(state: SwarmState) -> Literal["researcher", "developer", "planner"]:
    if state["target_agent"] == "@Developer":
        return "developer"
    elif state["target_agent"] == "@Planner":
        return "planner"
    return "researcher"


# 5. LangGraph Build & Compile Karo
workflow = StateGraph(SwarmState)

workflow.add_node("supervisor", supervisor_node)
workflow.add_node("researcher", researcher_node)
workflow.add_node("developer", developer_node)
workflow.add_node("planner", planner_node)

workflow.set_entry_point("supervisor")
workflow.add_conditional_edges(
    "supervisor",
    route_to_agent,
    {"researcher": "researcher", "developer": "developer", "planner": "planner"},
)

workflow.add_edge("researcher", END)
workflow.add_edge("developer", END)
workflow.add_edge("planner", END)

nexa_swarm = workflow.compile()


# Helper function jo chat.py call karega
def run_nexa_swarm(room_id: int, user_query: str) -> dict:
    result = nexa_swarm.invoke(
        {
            "room_id": room_id,
            "user_query": user_query,
            "clean_query": "",
            "script_type": "latin",
            "rag_context": "",
            "target_agent": "",
            "final_response": "",
        }
    )
    return {"agent_name": result["target_agent"], "response": result["final_response"]}
