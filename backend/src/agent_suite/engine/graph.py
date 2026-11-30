"""The workflow graph: seven steps laid out as nodes, three loops with code-enforced limits.

Each node sets state.route; the edges read it. A failed node routes to the failure path. The nodes that wait
for a person (ask, guided, approval, no_runbook, the L1 and L2 waits and the failure wait) only read state
before they pause.
"""

from __future__ import annotations

from collections.abc import Hashable
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from agent_suite.engine.deps import RunDeps
from agent_suite.engine.nodes.act import act
from agent_suite.engine.nodes.ask import ask
from agent_suite.engine.nodes.check import check
from agent_suite.engine.nodes.completeness import completeness
from agent_suite.engine.nodes.decide import decide, validate
from agent_suite.engine.nodes.diagnose import diagnose
from agent_suite.engine.nodes.failure import failure, failure_wait
from agent_suite.engine.nodes.guided import approval, approval_prep, automation, guided, interpret, no_runbook
from agent_suite.engine.nodes.handover import closing_check, closing_write, handover
from agent_suite.engine.nodes.l1 import close, l1_act, l1_wait, l2_wait
from agent_suite.engine.nodes.lookups import lookups
from agent_suite.engine.nodes.receive import receive
from agent_suite.engine.nodes.understand_tools import understand_tools
from agent_suite.engine.nodes.understand_turn import understand_turn
from agent_suite.engine.nodes.write import write
from agent_suite.engine.state import WorkflowState

# Every node that the step wrapper guards; try again continues from the one that failed.
RETRYABLE = (
    "receive",
    "lookups",
    "understand_turn",
    "understand_tools",
    "completeness",
    "diagnose",
    "decide",
    "validate",
    "write",
    "check",
    "act",
    "interpret",
    "approval_prep",
    "automation",
    "handover",
    "closing_write",
    "closing_check",
    "l1_act",
    "close",
)
SESSION_ROUTES: dict[Hashable, str] = {
    "guided": "guided",
    "approval_prep": "approval_prep",
    "interpret": "interpret",
    "diagnose": "diagnose",
    "closing": "closing_write",
    "handover": "handover",
}


def _by_route(state: WorkflowState) -> str:
    return state.route


def _next(default: str) -> Any:
    def route(state: WorkflowState) -> str:
        return "failure" if state.route == "failure" else default

    return route


def build_graph(checkpointer: BaseCheckpointSaver[Any]) -> Any:
    graph = StateGraph(WorkflowState, context_schema=RunDeps)
    nodes: dict[str, Any] = {
        "receive": receive,
        "lookups": lookups,
        "understand_turn": understand_turn,
        "understand_tools": understand_tools,
        "ask": ask,
        "completeness": completeness,
        "diagnose": diagnose,
        "decide": decide,
        "validate": validate,
        "write": write,
        "check": check,
        "act": act,
        "guided": guided,
        "interpret": interpret,
        "no_runbook": no_runbook,
        "approval_prep": approval_prep,
        "approval": approval,
        "automation": automation,
        "handover": handover,
        "closing_write": closing_write,
        "closing_check": closing_check,
        "l1_wait": l1_wait,
        "l2_wait": l2_wait,
        "l1_act": l1_act,
        "close": close,
        "failure": failure,
        "failure_wait": failure_wait,
    }
    for name, node in nodes.items():
        graph.add_node(name, node)

    fail: dict[Hashable, str] = {"failure": "failure"}
    retry_routes: dict[Hashable, str] = {name: name for name in RETRYABLE}
    graph.add_edge(START, "receive")
    graph.add_conditional_edges("receive", _next("lookups"), {"lookups": "lookups", **fail})
    graph.add_conditional_edges("lookups", _next("understand_turn"), {"understand_turn": "understand_turn", **fail})

    # Loop 1: Understand and the store manager.
    graph.add_conditional_edges(
        "understand_turn", _by_route, {"tools": "understand_tools", "complete": "completeness", **fail}
    )
    graph.add_conditional_edges(
        "understand_tools",
        _by_route,
        {"turn": "understand_turn", "ask": "ask", "turn_limit": "completeness", **fail},
    )
    graph.add_conditional_edges(
        "ask",
        _by_route,
        {"turn": "understand_turn", "works_now": "handover", "to_l1": "handover", "diagnose": "diagnose"},
    )
    graph.add_conditional_edges(
        "completeness",
        _by_route,
        {"turn": "understand_turn", "diagnose": "diagnose", "not_it": "decide", "to_l1": "handover", **fail},
    )

    # Loop 2: Diagnose, Decide, the plan validator, Write and Check, with no person in it.
    graph.add_conditional_edges("diagnose", _next("decide"), {"decide": "decide", **fail})
    graph.add_conditional_edges("decide", _by_route, {"validate": "validate", "write": "write", **fail})
    graph.add_conditional_edges("validate", _by_route, {"write": "write", "diagnose": "diagnose", "act": "act", **fail})
    graph.add_conditional_edges("write", _next("check"), {"check": "check", **fail})
    graph.add_conditional_edges("check", _by_route, {"act": "act", "diagnose": "diagnose", "write": "write", **fail})
    graph.add_conditional_edges(
        "act",
        _by_route,
        {"end": END, "ask": "ask", "no_runbook": "no_runbook", **SESSION_ROUTES, **fail},
    )

    # Loop 3: the guided session, the approved fix and the closing pass.
    graph.add_conditional_edges("guided", _by_route, SESSION_ROUTES)
    graph.add_conditional_edges("interpret", _by_route, {**SESSION_ROUTES, **fail})
    graph.add_conditional_edges("no_runbook", _by_route, {"handover": "handover"})
    graph.add_conditional_edges("approval_prep", _by_route, {"approval": "approval", **SESSION_ROUTES, **fail})
    graph.add_conditional_edges("approval", _by_route, {"automation": "automation", **SESSION_ROUTES})
    graph.add_conditional_edges("automation", _by_route, {**SESSION_ROUTES, **fail})
    graph.add_conditional_edges("handover", _by_route, {"closing": "closing_write", "l1_wait": "l1_wait", **fail})
    graph.add_conditional_edges("closing_write", _next("closing_check"), {"closing_check": "closing_check", **fail})
    graph.add_conditional_edges(
        "closing_check", _by_route, {"closing": "closing_write", "handover": "handover", **fail}
    )

    # The end: L1 and L2, and the failure path.
    graph.add_conditional_edges("l1_wait", _by_route, {"l1_act": "l1_act"})
    graph.add_conditional_edges("l2_wait", _by_route, {"l1_act": "l1_act"})
    graph.add_conditional_edges(
        "l1_act", _by_route, {"close": "close", "l1_wait": "l1_wait", "l2_wait": "l2_wait", **fail}
    )
    graph.add_conditional_edges("close", _by_route, {"end": END, **fail})
    graph.add_edge("failure", "failure_wait")
    graph.add_conditional_edges(
        "failure_wait",
        _by_route,
        {"l1_wait": "l1_wait", "l1_act": "l1_act", **retry_routes},
    )
    return graph.compile(checkpointer=checkpointer)
