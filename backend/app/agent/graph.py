from langgraph.graph import END, StateGraph

from app.agent.nodes import baseline, draft, enrich, gate, interrupt, mask, verify
from app.agent.state import InvestigationState


def route_after_gate(state: InvestigationState) -> str:
    if state.get("status") in {"AUTO_CLOSED", "MANUAL_QUEUE"}:
        return "end"
    return "mask"


def route_after_verify(state: InvestigationState) -> str:
    if state.get("status") == "RETRY":
        return "draft"
    if state.get("status") == "MANUAL_QUEUE":
        return "end"
    return "interrupt"


def build_graph():
    graph = StateGraph(InvestigationState)
    graph.add_node("baseline", baseline)
    graph.add_node("enrich", enrich)
    graph.add_node("gate", gate)
    graph.add_node("mask", mask)
    graph.add_node("draft", draft)
    graph.add_node("verify", verify)
    graph.add_node("interrupt", interrupt)
    graph.set_entry_point("baseline")
    graph.add_edge("baseline", "enrich")
    graph.add_edge("enrich", "gate")
    graph.add_conditional_edges("gate", route_after_gate, {"mask": "mask", "end": END})
    graph.add_edge("mask", "draft")
    graph.add_edge("draft", "verify")
    graph.add_conditional_edges("verify", route_after_verify, {"draft": "draft", "interrupt": "interrupt", "end": END})
    graph.add_edge("interrupt", END)
    return graph.compile()


investigation_graph = build_graph()


def default_tools() -> dict:
    return {}
