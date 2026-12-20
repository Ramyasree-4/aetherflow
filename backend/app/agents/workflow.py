from langgraph.graph import StateGraph, START, END

from app.agents.state import AgentState
from app.agents.classifier import classify_request
from app.agents.retriever import retrieve_knowledge
from app.agents.planner import create_plan
from app.agents.responder import generate_response


def build_agent():
    graph = StateGraph(AgentState)

    graph.add_node("classify", classify_request)
    graph.add_node("retrieve", retrieve_knowledge)
    graph.add_node("plan", create_plan)
    graph.add_node("respond", generate_response)

    graph.add_edge(START, "classify")
    graph.add_edge("classify", "retrieve")
    graph.add_edge("retrieve", "plan")
    graph.add_edge("plan", "respond")
    graph.add_edge("respond", END)

    return graph.compile()


agent = build_agent()