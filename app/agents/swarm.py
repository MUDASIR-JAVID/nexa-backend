from typing import TypedDict, Literal
from langgraph.graph import StateGraph, END
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import SystemMessage, HumanMessage
from langchain_groq import ChatGroq


from ..config import settings
from ..rag.rag_service import query_room_knowledge

# Groq LLM initialize karo
llm = ChatGroq(
    model="openai/gpt-oss-120b",
    groq_api_key=settings.groq_api_key,
    temperature=0.3,
)


# 1. Swarm ka State (Har node ke beech yahi data pass hoga)
class SwarmState(TypedDict):
    room_id: int
    user_query: str
    rag_context: str
    target_agent: str
    final_response: str


# 2. Router / Supervisor Node (RAG context nikalega aur agent choose karega)
def supervisor_node(state: SwarmState) -> SwarmState:
    query = state["user_query"]
    room_id = state["room_id"]

    # ChromaDB se is room ke relevant document chunks nikalo
    chunks = query_room_knowledge(room_id=room_id, query_text=query, top_k=15)
    context = (
        "\n---\n".join(chunks)
        if chunks
        else "No uploaded documents found for this room."
    )

    # Decide karo kis agent ko bhejna hai
    q_lower = query.lower()
    if "@developer" in q_lower:
        agent = "@Developer"
    elif "@planner" in q_lower:
        agent = "@Planner"
    else:
        agent = "@Researcher"

    return {**state, "rag_context": context, "target_agent": agent}


# 3. Specialized Agent Nodes
def researcher_node(state: SwarmState) -> SwarmState:
    prompt = f"""Tum Nexa ke @Researcher agent ho. Tumhara kaam group ke documents aur knowledge se accurate, concise research jawab dena hai.
    
Room Documents Context:
{state['rag_context']}"""

    res = llm.invoke(
        [SystemMessage(content=prompt), HumanMessage(content=state["user_query"])]
    )
    return {**state, "final_response": res.content}


def developer_node(state: SwarmState) -> SwarmState:
    prompt = f"""Tum Nexa ke @Developer agent ho. Tumhara kaam clean code likhna, bugs fix karna, aur technical architecture explain karna hai.

Room Documents Context:
{state['rag_context']}"""

    res = llm.invoke(
        [SystemMessage(content=prompt), HumanMessage(content=state["user_query"])]
    )
    return {**state, "final_response": res.content}


def planner_node(state: SwarmState) -> SwarmState:
    prompt = f"""Tum Nexa ke @Planner agent ho. Tumhara kaam projects ko tasks, milestones, aur timelines mein todna hai.

Room Documents Context:
{state['rag_context']}"""

    res = llm.invoke(
        [SystemMessage(content=prompt), HumanMessage(content=state["user_query"])]
    )
    return {**state, "final_response": res.content}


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
            "rag_context": "",
            "target_agent": "",
            "final_response": "",
        }
    )
    return {"agent_name": result["target_agent"], "response": result["final_response"]}
