import logging
from typing import Literal, Optional
import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, StateGraph

from app.agent.nodes import (
    ask_clarification_node,
    draft_message_node,
    escalate_node,
    finalize_node,
    find_candidates_node,
    human_approval_node,
    notify_candidate_node,
    parse_intent_node,
    resolve_instances_node,
)
from app.agent.state import SubState

logger = logging.getLogger("substiq.agent.graph")


def route_after_parse(state: SubState) -> Literal["ask_clarification", "resolve_instances"]:
    if state.get("status") == "needs_clarification":
        return "ask_clarification"
    return "resolve_instances"


def route_after_resolve(state: SubState) -> Literal["find_candidates", "__end__"]:
    if state.get("status") == "no_instances_found" or not state.get("affected_instances"):
        return "__end__"
    return "find_candidates"


def route_after_find(state: SubState) -> Literal["draft_message", "escalate"]:
    if state.get("status") == "no_candidates_found" or not state.get("candidates"):
        return "escalate"
    return "draft_message"


def route_after_draft(state: SubState) -> Literal["human_approval", "escalate"]:
    if state.get("status") == "candidates_exhausted":
        return "escalate"
    return "human_approval"


def route_after_approval(state: SubState) -> Literal["notify_candidate", "draft_message", "human_approval", "__end__"]:
    status = state.get("status")
    if status == "approved":
        return "notify_candidate"
    elif status == "candidate_switched":
        return "draft_message"
    elif status == "draft_edited":
        return "human_approval"
    return "__end__"


def route_after_finalize(state: SubState) -> Literal["__end__", "find_candidates", "draft_message", "escalate"]:
    status = state.get("status")
    if status == "next_instance":
        return "find_candidates"
    if status == "completed":
        return "__end__"
    curr_idx = state.get("current_candidate_index", 0)
    candidates = state.get("candidates", [])
    if curr_idx < len(candidates):
        return "draft_message"
    return "escalate"


def route_after_escalate(state: SubState) -> Literal["find_candidates", "__end__"]:
    if state.get("status") == "next_instance":
        return "find_candidates"
    return "__end__"


def _build_graph_builder() -> StateGraph:
    """Build the StateGraph structure (without checkpointer)."""
    builder = StateGraph(SubState)

    builder.add_node("parse_intent", parse_intent_node)
    builder.add_node("ask_clarification", ask_clarification_node)
    builder.add_node("resolve_instances", resolve_instances_node)
    builder.add_node("find_candidates", find_candidates_node)
    builder.add_node("draft_message", draft_message_node)
    builder.add_node("human_approval", human_approval_node)
    builder.add_node("notify_candidate", notify_candidate_node)
    builder.add_node("finalize", finalize_node)
    builder.add_node("escalate", escalate_node)

    builder.set_entry_point("parse_intent")

    builder.add_conditional_edges("parse_intent", route_after_parse)
    builder.add_edge("ask_clarification", END)
    builder.add_conditional_edges("resolve_instances", route_after_resolve)
    builder.add_conditional_edges("find_candidates", route_after_find)
    builder.add_conditional_edges("draft_message", route_after_draft)
    builder.add_conditional_edges("human_approval", route_after_approval)
    builder.add_edge("notify_candidate", "finalize")
    builder.add_conditional_edges("finalize", route_after_finalize)
    builder.add_conditional_edges("escalate", route_after_escalate)

    return builder


# Pre-built graph structure (reusable)
_graph_builder = _build_graph_builder()

# Lazy-initialized async checkpointer and compiled graph
_checkpointer: Optional[AsyncSqliteSaver] = None
_compiled_graph = None
_conn: Optional[aiosqlite.Connection] = None


async def get_graph():
    """Lazy-init the async checkpointer and return the compiled graph."""
    global _checkpointer, _compiled_graph, _conn
    if _compiled_graph is None:
        _conn = await aiosqlite.connect("checkpoints.db")
        _checkpointer = AsyncSqliteSaver(_conn)
        await _checkpointer.setup()
        _compiled_graph = _graph_builder.compile(checkpointer=_checkpointer)
        logger.info("LangGraph substitution workflow compiled with AsyncSqliteSaver.")
    return _compiled_graph


async def shutdown_graph():
    """Clean up the checkpointer connection."""
    global _conn, _compiled_graph, _checkpointer
    if _conn:
        await _conn.close()
        _conn = None
    _compiled_graph = None
    _checkpointer = None
