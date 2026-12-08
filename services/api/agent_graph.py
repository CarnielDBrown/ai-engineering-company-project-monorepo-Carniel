"""LangGraph flow for HealthCore policy questions."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from threading import RLock
from typing import Any, Literal, TypedDict
from uuid import uuid4

from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from data.pipelines.rag import generate_answer, retrieve
from agent_tools import lookup_inventory, lookup_ticket

MCP_DIR = Path(__file__).resolve().parents[2] / "mcps" / "healthcore-company-tools"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

from mcp_client import call_mcp_tool


class AgentState(TypedDict, total=False):
    question: str
    context: list[dict[str, Any]]
    route: Literal["rag", "ticket", "inventory", "both_ticket", "both_inventory", "incident_status"]
    route: Literal[
        "rag", "ticket", "inventory", "both_ticket", "both_inventory",
        "mcp_incident",
    ]
    tool_result: dict[str, Any]
    answer: str
    error: str
    trace: list[dict[str, Any]]


class AgentGraphError(RuntimeError):
    """Raised when a graph run cannot produce a result."""


class TraceStore:
    """In-process queryable trace store for development and evaluation."""

    def __init__(self) -> None:
        self._runs: dict[str, dict[str, Any]] = {}
        self._lock = RLock()

    def save(self, run_id: str, trace: list[dict[str, Any]], answer: str = "", error: str = "") -> None:
        with self._lock:
            self._runs[run_id] = {"run_id": run_id, "trace": trace, "answer": answer, "error": error}

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._runs.get(run_id)
            return {**record, "trace": list(record["trace"])} if record else None


TRACE_STORE = TraceStore()
CHECKPOINTER = MemorySaver()
INCIDENT_ID_PATTERN = re.compile(
    r"\b(?:incident|ticket)\s*(?:id\s*)?(?:#\s*)?(\d+)\b", re.IGNORECASE
)


def _record(trace: list[dict[str, Any]], node: str, produced: str) -> list[dict[str, Any]]:
    return [*trace, {"node": node, "produced": produced}]


def receive_node(state: AgentState) -> AgentState:
    question = str(state.get("question", "")).strip()
    trace = _record(state.get("trace", []), "receive", "valid question" if question else "blank question")
    return {"question": question, "context": [], "answer": "", "error": "", "trace": trace}


def route_receive(state: AgentState) -> Literal["route_intent", "error"]:
    if not state["question"]:
        return "error"
    return "route_intent"


def route_intent_node(state: AgentState) -> AgentState:
    question = state["question"].lower()
    incident_match = INCIDENT_ID_PATTERN.search(question)
    inventory_match = any(word in question for word in ("stock", "inventory", "product", "sku", "supply"))
    policy_match = any(word in question for word in (
        "policy", "procedure", "fee", "cancellation", "insurance", "referral",
        "patient", "medicare", "medicaid", "appointment", "bring"))

    if incident_match and "incident" in question and any(word in question for word in ("status", "state", "progress")):
        route = "incident_status"
        tool_result = {"incident_id": int(incident_match.group(1))}
    elif incident_match:
        route = "both_ticket" if policy_match else "ticket"
        tool_result = {"ticket_id": int(incident_match.group(1))}
    elif inventory_match:
        route = "both_inventory" if policy_match else "inventory"
        match = re.search(r"(?:stock|inventory|supply|product)\s+(?:of|for)?\s*([a-z][a-z0-9 _-]{2,40})", question)
        tool_result = {"product_query": match.group(1).strip() if match else None}
    else:
        route = "rag"
        tool_result = {}

    return {**state, "route": route, "tool_result": tool_result,
            "trace": _record(state.get("trace", []), "route_intent", f"routed to {route}")}


def route_intent(state: AgentState) -> Literal["retrieve", "ticket", "inventory", "incident_status"]:
    route = state["route"]
    if route == "incident_status":
        return "incident_status"
    if route in ("rag", "both_ticket", "both_inventory"):
        return "retrieve"
    return "ticket" if route == "ticket" else "inventory"
def route_receive(state: AgentState) -> Literal["route", "error"]:
    return "error" if not state["question"] else "route"


async def _call_incident_mcp(incident_id: int) -> Any:
    server_url = os.getenv("MCP_AGENT_URL")
    access_token = os.getenv("MCP_AGENT_ACCESS_TOKEN")
    if not server_url or not access_token:
        raise RuntimeError("MCP incident lookup is not configured")
    client = MultiServerMCPClient({
        "healthcore": {
            "transport": "http",
            "url": server_url,
            "headers": {"Authorization": f"Bearer {access_token}"},
        },
    })
    tools = await client.get_tools(server_name="healthcore")
    status_tool = next((tool for tool in tools if tool.name == "manage_incident_ticket"), None)
    if status_tool is None:
        raise RuntimeError("MCP incident status tool is unavailable")
    return await status_tool.ainvoke({"action": "get_status", "incident_id": incident_id})


def lookup_incident_status(incident_id: int) -> str:
    result = call_mcp_tool("incident_lookup", {"incident_id": incident_id})
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (TypeError, ValueError):
            raise RuntimeError("MCP incident status lookup failed") from None
    if not isinstance(result, dict) or result.get("error") or result.get("error_code") or not result.get("status"):
        raise RuntimeError("MCP incident status lookup failed")
    return f"Incident {incident_id} is currently {result['status']}."


def incident_lookup_node(state: AgentState) -> AgentState:
    match = INCIDENT_ID_PATTERN.search(state["question"])
    if match is None:
        return {
            **state,
            "answer": "Please include an incident ID so I can check its current status.",
            "trace": _record(state.get("trace", []), "mcp_incident", "missing incident ID"),
        }
    incident_id = int(match.group(1))
    try:
        answer = lookup_incident_status(incident_id)
        produced = "incident status retrieved via MCP"
    except Exception:
        answer = "I could not retrieve that incident status right now. Please try again later."
        produced = "MCP lookup unavailable; returned a safe fallback"
    return {
        **state,
        "answer": answer,
        "trace": _record(state.get("trace", []), "mcp_incident", produced),
    }


def _tool_result(payload: Any, identifier_key: str, identifier: int | None = None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {"found": False, "error": "service_error"}
    result = dict(payload)
    result.setdefault(identifier_key, identifier)
    result["found"] = not bool(result.get("error") or result.get("error_code"))
    return result


def lookup_ticket_node(state: AgentState) -> AgentState:
    ticket_id = int(state["tool_result"]["ticket_id"])
    try:
        result = _tool_result(call_mcp_tool("incident_lookup", {"incident_id": ticket_id}), "ticket_id", ticket_id)
    except Exception:
        result = {"found": False, "ticket_id": ticket_id, "error": "service_error"}
    produced = "ticket found" if result["found"] else "ticket lookup unavailable or not found"
    return {**state, "tool_result": result,
            "trace": _record(state.get("trace", []), "lookup_ticket", produced)}


def lookup_inventory_node(state: AgentState) -> AgentState:
    requested = state["tool_result"]
    try:
        payload = call_mcp_tool("inventory_lookup", {
            "product_id": requested.get("product_id"),
            "product_query": requested.get("product_query"),
        })
        result = _tool_result(payload, "product_id", requested.get("product_id"))
    except Exception:
        result = {"found": False, "error": "service_error"}
    produced = "inventory found" if result["found"] else "inventory lookup unavailable or not found"
    return {**state, "tool_result": result,
            "trace": _record(state.get("trace", []), "lookup_inventory", produced)}


def route_tool(state: AgentState) -> Literal["synthesize", "tool_failure"]:
    return "synthesize" if state["tool_result"].get("found") else "tool_failure"


def tool_failure_node(state: AgentState) -> AgentState:
    if state["route"] in ("ticket", "both_ticket"):
        answer = "I couldn't confirm that ticket's status right now because the incident service did not return a usable record."
    else:
        answer = "I couldn't confirm that inventory item's stock right now because the inventory service did not return a usable record."
    return {**state, "answer": answer,
            "trace": _record(state.get("trace", []), "tool_failure", "honest fallback answer")}


def synthesize_node(state: AgentState) -> AgentState:
    result = state["tool_result"]
    if state["route"] == "ticket":
        answer = (f"Ticket {result.get('ticket_id')} is currently {result.get('status', 'unknown')}, "
                  f"category {result.get('category', 'unknown')}, branch {result.get('branch', 'unknown')}.")
    elif state["route"] == "inventory":
        answer = (f"{result.get('name', 'The requested product')} ({result.get('sku', 'unknown SKU')}) has "
                  f"{result.get('current_stock', 'unknown')} units of stock.")
    else:
        safe_fields = ("ticket_id", "product_id", "status", "category", "branch", "name", "sku", "current_stock")
        safe_result = {key: result[key] for key in safe_fields if result.get(key) is not None}
        context = [*state["context"], {
            "source_document": "live-tool", "section": "Operational result",
            "text": f"Live tool result: {safe_result}",
        }]
        answer = generate_answer(state["question"], context)
    return {**state, "answer": answer,
            "trace": _record(state.get("trace", []), "synthesize_answer", "synthesized final answer")}
def route_intent_node(state: AgentState) -> AgentState:
    question = state["question"].lower()
    incident_match = re.search(
        r"\bincident\s*(?:id\s*)?(?:#\s*)?(\d{1,10})\b", question
    )
    ticket_match = re.search(r"(?:ticket|incident)[^0-9]{0,20}(\d{1,10})", question)
    inventory_match = any(word in question for word in ("stock", "inventory", "product", "sku", "supply"))
    policy_match = any(word in question for word in (
        "policy", "procedure", "fee", "cancellation", "insurance", "referral",
        "patient", "medicare", "medicaid", "new appointment", "bring",
    ))

    if incident_match:
        route = "mcp_incident"
        tool_result = {"incident_id": int(incident_match.group(1))}
    elif ticket_match:
        route = "both_ticket" if policy_match else "ticket"
        tool_result = {"ticket_id": int(ticket_match.group(1))}
    elif inventory_match:
        route = "both_inventory" if policy_match else "inventory"
        query_match = re.search(r"(?:stock|inventory|supply)\s+(?:of|for)?\s*([a-z][a-z0-9 _-]{2,40})", question)
        tool_result = {"product_query": query_match.group(1).strip() if query_match else None}
    else:
        route = "rag"
        tool_result = {}

    return {
        **state,
        "route": route,
        "tool_result": tool_result,
        "trace": _record(state.get("trace", []), "route_intent", f"routed to {route}"),
    }


def route_intent(
    state: AgentState,
) -> Literal["retrieve", "ticket", "inventory", "mcp_incident", "error"]:
    if not state["question"]:
        return "error"
    route = state["route"]
    if route in ("rag", "both_ticket", "both_inventory"):
        return "retrieve"
    if route == "ticket":
        return "ticket"
    if route == "mcp_incident":
        return "mcp_incident"
    return "inventory"


def retrieve_node(state: AgentState) -> AgentState:
    context = retrieve(state["question"])
    produced = f"retrieved {len(context)} grounded chunk(s)"
    return {
        **state,
        "context": context,
        "trace": _record(state.get("trace", []), "retrieve", produced),
    }


def route_retrieval(state: AgentState) -> Literal["generate", "ticket", "inventory", "no_context"]:
    if state["route"] in ("both_ticket", "both_inventory"):
        return "ticket" if state["route"] == "both_ticket" else "inventory"
    return "generate" if state.get("context") else "no_context"
    route = state["route"]
    if route in ("both_ticket", "both_inventory"):
        return "ticket" if route == "both_ticket" else "inventory"
    if not state.get("context"):
        return "no_context"
    return "generate"


def lookup_ticket_node(state: AgentState) -> AgentState:
    ticket_id = int(state["tool_result"]["ticket_id"])
    result = lookup_ticket(ticket_id)
    tool_result = result.model_dump(mode="json")
    produced = "ticket found" if result.found else f"ticket lookup fallback: {result.error or 'not found'}"
    return {
        **state,
        "tool_result": tool_result,
        "trace": _record(state.get("trace", []), "lookup_ticket", produced),
    }


def lookup_inventory_node(state: AgentState) -> AgentState:
    requested = state["tool_result"]
    result = lookup_inventory(
        product_id=requested.get("product_id"),
        product_query=requested.get("product_query"),
    )
    tool_result = result.model_dump(mode="json")
    produced = "inventory found" if result.found else f"inventory lookup fallback: {result.error or 'not found'}"
    return {
        **state,
        "tool_result": tool_result,
        "trace": _record(state.get("trace", []), "lookup_inventory", produced),
    }


def route_tool(state: AgentState) -> Literal["synthesize", "tool_failure"]:
    return "synthesize" if state["tool_result"].get("found") else "tool_failure"


def tool_failure_node(state: AgentState) -> AgentState:
    route = state["route"]
    if route in ("ticket", "both_ticket"):
        failure = "I couldn't confirm that ticket's status right now because the incident service did not return a usable record."
    else:
        failure = "I couldn't confirm that inventory item's stock right now because the inventory service did not return a usable record."
    if route in ("both_ticket", "both_inventory") and state.get("context"):
        answer = generate_answer(
            state["question"],
            [*state["context"], {
                "source_document": "tool-status",
                "section": "Operational result",
                "text": failure,
            }],
        )
    else:
        answer = failure
    return {
        **state,
        "answer": answer,
        "trace": _record(state.get("trace", []), "tool_failure", "honest fallback answer"),
    }


def synthesize_node(state: AgentState) -> AgentState:
    tool_result = state["tool_result"]
    if state["route"] == "ticket":
        answer = (
            f"Ticket {tool_result['ticket_id']} is currently {tool_result['status']}, "
            f"category {tool_result['category']}, branch {tool_result['branch']}."
        )
    elif state["route"] == "inventory":
        answer = (
            f"{tool_result['name']} ({tool_result['sku']}) has "
            f"{tool_result['current_stock']} units of stock."
        )
    else:
        tool_text = (
            f"Live tool result: {tool_result}"
            if tool_result
            else "No live tool result was available."
        )
        context = [*state["context"], {
            "source_document": "live-tool",
            "section": "Operational result",
            "text": tool_text,
        }]
        answer = generate_answer(state["question"], context)
    return {
        **state,
        "answer": answer,
        "trace": _record(state.get("trace", []), "synthesize_answer", "synthesized final answer"),
    }


def generate_node(state: AgentState) -> AgentState:
    answer = generate_answer(state["question"], state["context"])
    return {
        **state,
        "answer": answer,
        "trace": _record(state.get("trace", []), "generate", "generated grounded answer"),
    }


def no_context_node(state: AgentState) -> AgentState:
    answer = "I don't have enough HealthCore knowledge in the current policy library to answer that safely. Please verify it with the appropriate HealthCore team."
    return {
        **state,
        "answer": answer,
        "trace": _record(state.get("trace", []), "no_context", "answered honestly with no context"),
    }


def error_node(state: AgentState) -> AgentState:
    error = "The question cannot be blank."
    return {
        **state,
        "error": error,
        "trace": _record(state.get("trace", []), "error", error),
    }


def build_agent_graph():
    """Build and compile the graph before any run."""
    graph = StateGraph(AgentState)
    graph.add_node("receive", receive_node)
    graph.add_node("route_intent", route_intent_node)
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("lookup_ticket", lookup_ticket_node)
    graph.add_node("lookup_inventory", lookup_inventory_node)
    graph.add_node("tool_failure", tool_failure_node)
    graph.add_node("synthesize_answer", synthesize_node)
    graph.add_node("mcp_incident", incident_lookup_node)
    graph.add_node("generate", generate_node)
    graph.add_node("no_context", no_context_node)
    graph.add_node("error", error_node)
    graph.add_node("mcp_incident", incident_lookup_node)

    graph.add_edge(START, "receive")
    graph.add_conditional_edges("receive", route_receive,
                                {"route_intent": "route_intent", "error": "error"})
    graph.add_conditional_edges("route_intent", route_intent, {
        "retrieve": "retrieve", "ticket": "lookup_ticket", "inventory": "lookup_inventory",
        "incident_status": "mcp_incident",
    })
    graph.add_conditional_edges("retrieve", route_retrieval, {
        "generate": "generate", "ticket": "lookup_ticket", "inventory": "lookup_inventory", "no_context": "no_context",
    })
    graph.add_conditional_edges("lookup_ticket", route_tool,
                                {"synthesize": "synthesize_answer", "tool_failure": "tool_failure"})
    graph.add_conditional_edges("lookup_inventory", route_tool,
                                {"synthesize": "synthesize_answer", "tool_failure": "tool_failure"})
    graph.add_edge("synthesize_answer", END)
    graph.add_edge("tool_failure", END)
    graph.add_edge("generate", END)
    graph.add_conditional_edges("receive", route_receive, {"route": "route_intent", "error": "error"})
    graph.add_conditional_edges("route_intent", route_intent, {
        "retrieve": "retrieve",
        "ticket": "lookup_ticket",
        "inventory": "lookup_inventory",
        "mcp_incident": "mcp_incident",
        "error": "error",
    })
    graph.add_conditional_edges("retrieve", route_retrieval, {
        "generate": "generate",
        "ticket": "lookup_ticket",
        "inventory": "lookup_inventory",
        "no_context": "no_context",
    })
    graph.add_conditional_edges("lookup_ticket", route_tool, {"synthesize": "synthesize_answer", "tool_failure": "tool_failure"})
    graph.add_conditional_edges("lookup_inventory", route_tool, {"synthesize": "synthesize_answer", "tool_failure": "tool_failure"})
    graph.add_edge("synthesize_answer", END)
    graph.add_edge("tool_failure", END)
    graph.add_edge("mcp_incident", END)
    graph.add_edge("generate", END)
    graph.add_edge("no_context", END)
    graph.add_edge("error", END)

    compiled = graph.compile(checkpointer=CHECKPOINTER)
    if not hasattr(compiled, "invoke"):
        raise AgentGraphError("Compiled LangGraph is missing the invoke entry point")
    return compiled


AGENT_GRAPH = build_agent_graph()


def get_checkpoint(run_id: str) -> dict[str, Any] | None:
    """Return a checkpoint summary for a run when one exists."""
    config = {"configurable": {"thread_id": run_id}}
    checkpoint = CHECKPOINTER.get_tuple(config)
    if checkpoint is None:
        return None
    checkpoint_id = checkpoint.checkpoint.get("id")
    return {
        "run_id": run_id,
        "checkpoint_id": str(checkpoint_id) if checkpoint_id else None,
    }


def run_agent_graph(question: str) -> dict[str, Any]:
    """Invoke the compiled graph once and persist a queryable trace."""
    run_id = str(uuid4())
    config = {"configurable": {"thread_id": run_id}}
    try:
        result = AGENT_GRAPH.invoke(
            {"question": question, "trace": []},
            config=config,
        )
    except Exception as error:
        trace = [{"node": "graph", "produced": "run failed"}]
        TRACE_STORE.save(run_id, trace, error="The agent could not complete the request.")
        raise AgentGraphError("The agent could not complete the request") from error

    trace = result.get("trace", [])
    answer = result.get("answer", "")
    error = result.get("error", "")
    TRACE_STORE.save(run_id, trace, answer=answer, error=error)
    return {"run_id": run_id, "answer": answer, "error": error, "trace": trace}


def get_agent_trace(run_id: str) -> dict[str, Any] | None:
    return TRACE_STORE.get(run_id)
