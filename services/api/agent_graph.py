"""LangGraph flow for HealthCore policy questions."""

from __future__ import annotations

from threading import RLock
from typing import Any, Literal, TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from data.pipelines.rag import generate_answer, retrieve


class AgentState(TypedDict, total=False):
    question: str
    context: list[dict[str, Any]]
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


def _record(trace: list[dict[str, Any]], node: str, produced: str) -> list[dict[str, Any]]:
    return [*trace, {"node": node, "produced": produced}]


def receive_node(state: AgentState) -> AgentState:
    question = str(state.get("question", "")).strip()
    trace = _record(state.get("trace", []), "receive", "valid question" if question else "blank question")
    return {"question": question, "context": [], "answer": "", "error": "", "trace": trace}


def route_receive(state: AgentState) -> Literal["retrieve", "error"]:
    return "error" if not state["question"] else "retrieve"


def retrieve_node(state: AgentState) -> AgentState:
    context = retrieve(state["question"])
    produced = f"retrieved {len(context)} grounded chunk(s)"
    return {
        **state,
        "context": context,
        "trace": _record(state.get("trace", []), "retrieve", produced),
    }


def route_retrieval(state: AgentState) -> Literal["generate", "no_context"]:
    return "generate" if state.get("context") else "no_context"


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
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("generate", generate_node)
    graph.add_node("no_context", no_context_node)
    graph.add_node("error", error_node)

    graph.add_edge(START, "receive")
    graph.add_conditional_edges("receive", route_receive, {"retrieve": "retrieve", "error": "error"})
    graph.add_conditional_edges("retrieve", route_retrieval, {"generate": "generate", "no_context": "no_context"})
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
