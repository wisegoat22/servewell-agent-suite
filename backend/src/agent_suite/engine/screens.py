"""One contract for every wait.

The store manager's three waits (a question round, a guided step, the decision on a fix) share one screen
shape and one answer shape, so they look the same on the store page. L1's confirmations use the same
mechanism with their own actions. An answer can only hold what its screen offers.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from agent_suite.domain.exceptions import ValidationFailedError
from agent_suite.domain.models import RoundQuestion, SourceRef

ASSISTANT_LINE = "This comes from the AI assistant of L1 support. You can ask for an L1 person at any time."
OTHER_CHOICE = "something_else"
NOT_SURE_CHOICE = "not_sure"

ScreenKind = Literal[
    "question", "steps", "approval", "no_runbook", "waiting_l1", "closed", "unavailable", "l1_wait", "l2_wait"
]
StoreAction = Literal["submit", "works_now", "need_person", "cannot_do", "approve", "decline", "expired", "done"]
L1Action = Literal[
    "confirm_closure", "reopen", "resolve", "escalate", "route_out", "l2_report", "send_to_l1", "try_again", "expired"
]


class ScreenLine(BaseModel):
    text: str
    sources: list[SourceRef] = Field(default_factory=list)
    already_tried: bool = False


class ScreenChoice(BaseModel):
    id: str
    label: str
    asset_id: str = ""


class ScreenQuestion(BaseModel):
    id: str
    fact: str = ""
    text: str
    choices: list[ScreenChoice] = Field(default_factory=list)
    source: SourceRef | None = None
    # The free-text answer: its label on screen and the hint in its text box.
    other_label: str = "Something else"
    other_hint: str = ""


class ScreenPayload(BaseModel):
    screen_id: str
    run_id: str
    ticket_id: str
    audience: Literal["store", "l1", "l2"] = "store"
    kind: ScreenKind
    step_number: int = 0
    steps_total_estimate: int = 0
    actor: str = "store_staff"
    title: str
    lines: list[ScreenLine] = Field(default_factory=list)
    questions: list[ScreenQuestion] = Field(default_factory=list)
    buttons: list[str] = Field(default_factory=list)
    expires_at: str | None = None
    assistant_line: str = ASSISTANT_LINE
    approval: dict[str, Any] | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class AnswerEntry(BaseModel):
    question_id: str
    kind: Literal["choice", "other", "not_sure"]
    choice_id: str = ""
    text: str = Field(default="", max_length=1000)


class Answer(BaseModel):
    """What comes back for a screen: its id, one action, and one entry for each question on it."""

    screen_id: str
    action: str
    entries: list[AnswerEntry] = Field(default_factory=list)
    actor: str = ""
    note: str = Field(default="", max_length=2000)
    data: dict[str, Any] = Field(default_factory=dict)


def question_screen(
    *,
    screen_id: str,
    run_id: str,
    ticket_id: str,
    questions: list[RoundQuestion],
    expires_at: str,
    round_no: int,
) -> ScreenPayload:
    return ScreenPayload(
        screen_id=screen_id,
        run_id=run_id,
        ticket_id=ticket_id,
        kind="question",
        step_number=round_no,
        steps_total_estimate=0,
        actor="store_staff",
        title="A quick question about your problem"
        if len(questions) == 1
        else "A few quick questions about your problem",
        questions=[
            ScreenQuestion(
                id=f"q{index + 1}",
                fact=question.fact,
                text=question.text,
                choices=[ScreenChoice(id=c.id, label=c.label, asset_id=c.asset_id) for c in question.choices],
                other_label=question.other_label,
                other_hint=question.other_hint,
            )
            for index, question in enumerate(questions)
        ],
        buttons=["submit", "works_now", "need_person"],
        expires_at=expires_at,
    )


def validate_answer(screen: ScreenPayload, answer: Answer) -> None:
    """Refuse anything the screen did not offer: an unknown action, question or choice."""
    if answer.screen_id != screen.screen_id:
        raise ValidationFailedError("The answer is for another screen.")
    allowed = set(screen.buttons) | {"expired"}
    if answer.action not in allowed:
        raise ValidationFailedError(f"This screen does not offer the action {answer.action}.")
    if answer.action != "submit":
        return
    questions = {q.id: q for q in screen.questions}
    seen: set[str] = set()
    for entry in answer.entries:
        question = questions.get(entry.question_id)
        if question is None:
            raise ValidationFailedError(f"The screen has no question {entry.question_id}.")
        if entry.question_id in seen:
            raise ValidationFailedError(f"Question {entry.question_id} was answered twice.")
        seen.add(entry.question_id)
        if entry.kind == "choice" and entry.choice_id not in {c.id for c in question.choices}:
            raise ValidationFailedError(f"Choice {entry.choice_id} is not offered for {entry.question_id}.")
        if entry.kind == "other" and not entry.text.strip():
            raise ValidationFailedError("Something else needs a short text.")
    if questions and seen != set(questions):
        raise ValidationFailedError("Every question on the screen needs an answer.")


def answer_as_text(screen: ScreenPayload, answer: Answer) -> list[dict[str, str]]:
    """The answers in plain words, one entry per question, for the agent and for L1."""
    rows: list[dict[str, str]] = []
    questions = {q.id: q for q in screen.questions}
    for entry in answer.entries:
        question = questions[entry.question_id]
        if entry.kind == "choice":
            choice = next(c for c in question.choices if c.id == entry.choice_id)
            shown = choice.asset_id and choice.asset_id not in choice.label
            value = choice.label + (f" (asset {choice.asset_id})" if shown else "")
        elif entry.kind == "other":
            value = f"{question.other_label}: {entry.text.strip()}"
        else:
            value = "I am not sure"
        rows.append(
            {
                "question": question.text,
                "fact": question.fact,
                "answer": value,
                "kind": entry.kind,
                "choice_id": entry.choice_id or "",
            }
        )
    return rows
