"""ask_store_manager: the Understand agent's one tool that is not a platform function.

It puts a question round on the store manager's screen. The agent names the missing facts; code writes the
questions and their choices (guardrails/question_check.py). In a one-pass run nobody can answer: the tool does not
pause, stores the questions as would ask, and tells the agent to work from what the ticket states.
"""

from __future__ import annotations

from typing import Any

from anthropic import transform_schema

from agent_suite.domain.models import AskInput

ASK_TOOL = "ask_store_manager"

NO_ANSWER_ONE_PASS = (
    "No one can answer questions in this run. The questions were recorded as questions you would have asked. "
    "Work from what the ticket and the lookups state, and return the UnderstandForm."
)
ROUND_LIMIT_REACHED = (
    "The limit of question rounds is reached. Do not ask again. Return the UnderstandForm with what you have, "
    "and list what is still unknown in open_questions."
)


def ask_tool_definition() -> dict[str, Any]:
    return {
        "name": ASK_TOOL,
        "description": (
            "Ask the store manager about one fact the ticket does not give and no lookup can answer: device, "
            "error, steps_tried, impact or problem. The store manager sees one question per screen, so name the "
            "one fact to ask next; after the answer you decide again what is still missing. You do not write the "
            "question or its choices: code writes them from ServeWell's data, so the store manager only sees "
            "grounded choices or a text box. For the device fact, set device_type to the kind of device the "
            "problem is about, written as in the store's device list (for example Receipt Printer), and set "
            "suggestion to the asset id of this store's device the ticket points to when it points to one without "
            "naming it; the store manager is then asked to confirm it. For the impact fact, set suggestion to the "
            "level the ticket's words point to (critical, high, medium or low) when they point to one without "
            "saying it plainly; the store manager confirms it. Otherwise leave device_type and suggestion empty. "
            "Set settled_device to the asset id of the device you have settled on from the ticket or the answers "
            "so far, for example after the store manager typed that the store has only one printer, or leave it "
            "empty; code uses it for the next question, such as that printer's own lights, only if it is a device "
            "the store manager was shown in this run."
        ),
        "input_schema": transform_schema(AskInput),
        "strict": True,
    }
