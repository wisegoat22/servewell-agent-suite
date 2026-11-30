"""Every question round is built here, by code, from configs/question_choices.yaml and the data, so that no
model text reaches a question screen.

The agent names the missing facts and, for the device and the impact, what the ticket points to. Code writes the
question and its choices:

1. Device: the store's own devices of the kind the problem is about. When the ticket points to one device, or the
   store has only one of that kind, the store manager is asked to confirm it.
2. Impact: the four impact levels of the escalation procedure. When the ticket's words point to a level, the store
   manager is asked to confirm it; the confirmed level sets the base priority in code.
3. Error: for a printer make with a light table in its spec sheet, what the person can see (colour and pattern);
   otherwise an open question. A text box for the message is always there.
4. Steps tried and anything else about the problem: open questions, answered in the store's own words.

A question about a fact that is already answered is dropped, and a round holds at most three questions. The screen
adds "I am not sure" by itself.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import yaml

from agent_suite.config import get_settings
from agent_suite.domain.models import (
    AskFact,
    Asset,
    LookupContext,
    RoundChoice,
    RoundQuestion,
    SourceRef,
    TicketRecord,
    UnderstandForm,
)

FACT_FIELDS = {"device": "device", "error": "error", "steps_tried": "steps_tried", "impact": "impact"}
DIFFERENT_DEVICE = "different_device"


@lru_cache(maxsize=1)
def question_config() -> dict[str, Any]:
    raw = yaml.safe_load((get_settings().config_dir / "question_choices.yaml").read_text(encoding="utf-8"))
    return raw or {}


def impact_levels() -> list[RoundChoice]:
    return [RoundChoice(id=c["id"], label=c["label"], asset_id="") for c in question_config()["impact"]["levels"]]


@dataclass
class QuestionCheck:
    kept: list[RoundQuestion] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def answered_facts(record: TicketRecord, form: UnderstandForm | None) -> set[str]:
    """Facts already answered: from the agent's last form, or from an earlier round's answer."""
    answered: set[str] = set()
    if form is not None:
        for fact, attribute in FACT_FIELDS.items():
            if getattr(form, attribute).status != "unknown":
                answered.add(fact)
    for round_record in record.rounds:
        for answer in round_record.answers:
            if answer.get("fact") in FACT_FIELDS and answer.get("choice_id") != DIFFERENT_DEVICE:
                answered.add(str(answer["fact"]))
    return answered


def device_label(asset: Asset) -> str:
    return f"{asset.asset_type.lower()}, {asset.make} ({asset.asset_id})"


def _choices(items: list[dict[str, Any]]) -> list[RoundChoice]:
    return [RoundChoice(id=c["id"], label=c["label"], asset_id="") for c in items]


def declined_devices(record: TicketRecord) -> set[str]:
    """Devices the store manager said no to: the device a confirm question offered, answered "a different
    device". They are not offered for confirmation again."""
    declined: set[str] = set()
    for round_record in record.rounds:
        question = next((q for q in round_record.questions if q.fact == "device"), None)
        answer = next((a for a in round_record.answers if a.get("fact") == "device"), None)
        if question and question.choices and answer and answer.get("choice_id") == DIFFERENT_DEVICE:
            declined.add(question.choices[0].asset_id)
    return declined


def _device_question(
    ask: AskFact, assets: list[Asset], max_choices: int, declined: set[str] | None = None
) -> tuple[RoundQuestion | None, Asset | None, str]:
    """The device question, the device it asks the store manager to confirm (if any), and a note. A device the
    store manager already said no to is left out, and then the store's other devices are listed."""
    words = question_config()["device"]
    declined = declined or set()
    if declined:
        assets = [a for a in assets if a.asset_id not in declined]
        ask = AskFact(fact=ask.fact, device_type="", suggestion="" if ask.suggestion in declined else ask.suggestion)
    by_id = {a.asset_id: a for a in assets}
    suggested = by_id.get(ask.suggestion.strip())
    kind = ask.device_type.strip().lower() or (suggested.asset_type.lower() if suggested else "")
    same_kind = [a for a in assets if a.asset_type.lower() == kind] if kind else []
    candidates = same_kind or assets
    note = ""
    if ask.suggestion.strip() and suggested is None:
        note = (
            f"The suggested device {ask.suggestion} is not an asset of this store, so the store's devices are listed."
        )
    if suggested is None and len(same_kind) == 1 and not declined:
        suggested = same_kind[0]
    if not candidates:
        return None, None, "The store has no devices on record, so the device question was not asked."
    if suggested is None:
        choices = [
            RoundChoice(id=a.asset_id, label=device_label(a), asset_id=a.asset_id) for a in candidates[:max_choices]
        ]
        return RoundQuestion(fact="device", text=words["ask"], choices=choices), None, note
    others = [a for a in candidates if a.asset_id != suggested.asset_id][: max_choices - 1]
    choices = [
        RoundChoice(
            id=suggested.asset_id,
            label=words["confirm_yes"].format(device=device_label(suggested)),
            asset_id=suggested.asset_id,
        )
    ]
    choices += [
        RoundChoice(id=a.asset_id, label=words["confirm_other"].format(device=device_label(a)), asset_id=a.asset_id)
        for a in others
    ]
    if not others:
        choices.append(RoundChoice(id=DIFFERENT_DEVICE, label=words["confirm_different"], asset_id=""))
    question = RoundQuestion(
        fact="device", text=words["confirm"].format(device=device_label(suggested)), choices=choices
    )
    return question, suggested, note


def _impact_question(ask: AskFact) -> RoundQuestion:
    words = question_config()["impact"]
    levels = impact_levels()
    suggested = next((c for c in levels if c.id == ask.suggestion.strip().lower()), None)
    if suggested is None:
        return RoundQuestion(fact="impact", text=words["ask"], choices=levels)
    choices = [RoundChoice(id=suggested.id, label=words["confirm_yes"], asset_id="")]
    choices += [
        RoundChoice(id=c.id, label=words["confirm_other_prefix"] + c.label, asset_id="")
        for c in levels
        if c.id != suggested.id
    ]
    return RoundQuestion(fact="impact", text=words["confirm"].format(level=suggested.label.lower()), choices=choices)


def _error_question(make: str) -> RoundQuestion:
    words = question_config()["error"]
    lights = (words.get("lights") or {}).get(make)
    if lights:
        choices = [
            RoundChoice(
                id=c["id"],
                label=c["label"],
                asset_id="",
                source=SourceRef(doc_id=lights["doc_id"], heading_path=lights["heading"], quote=c["quote"]),
            )
            for c in lights["choices"]
        ]
        return RoundQuestion(
            fact="error",
            text=words["ask"],
            choices=choices,
            other_label=words["other_label"],
            other_hint=words["other_hint"],
        )
    return RoundQuestion(
        fact="error",
        text=words["ask"],
        choices=_choices(words["open"]["choices"]),
        other_label=words["open"]["other_label"],
        other_hint=words["other_hint"],
    )


def _open_question(fact: str) -> RoundQuestion:
    words = question_config()[fact]
    return RoundQuestion(
        fact=fact,
        text=words["ask"],
        choices=_choices(words.get("choices") or []),
        other_label=words["other_label"],
        other_hint=words["other_hint"],
    )


def offered_devices(record: TicketRecord) -> set[str]:
    """The devices the store manager was shown in a device question in this run."""
    return {
        c.asset_id for r in record.rounds for q in r.questions if q.fact == "device" for c in q.choices if c.asset_id
    }


def known_device(lookups: LookupContext | None, record: TicketRecord, settled: str = "") -> Asset | None:
    """The device the run has settled on so far: a device the store manager picked; the device the agent settled
    on from a typed answer, if the store manager was shown it in this run; the record's device; the ticket's."""
    if lookups is None:
        return None
    by_id = {a.asset_id: a for a in lookups.store_assets}
    for round_record in reversed(record.rounds):
        for answer in round_record.answers:
            if answer.get("fact") == "device" and answer.get("choice_id") in by_id:
                return by_id[str(answer["choice_id"])]
    if settled in by_id and settled in offered_devices(record):
        return by_id[settled]
    if lookups.device is not None and lookups.device_check is not None and lookups.device_check.valid:
        return lookups.device
    if lookups.ticket_asset is not None and lookups.ticket_asset_check is not None and lookups.ticket_asset_check.valid:
        return lookups.ticket_asset
    return None


def build_questions(
    asks: Sequence[AskFact],
    *,
    lookups: LookupContext | None,
    record: TicketRecord,
    already_answered: set[str],
    max_questions: int,
    max_choices: int,
    settled_device: str = "",
) -> QuestionCheck:
    result = QuestionCheck()
    settled = settled_device.strip()
    if settled and lookups is not None:
        if settled in offered_devices(record) and settled in {a.asset_id for a in lookups.store_assets}:
            result.notes.append(f"The agent settled on {settled}, a device the store manager was shown.")
        else:
            result.notes.append(f"Not used: the agent settled on {settled}, which the store manager was not shown.")
    assets = lookups.store_assets if lookups is not None else []
    wanted: list[AskFact] = []
    for ask in asks:
        if any(w.fact == ask.fact for w in wanted):
            result.notes.append(f"Dropped a second question about {ask.fact}.")
        elif ask.fact in already_answered:
            result.notes.append(f"Dropped the question about {ask.fact}: that fact is already answered.")
        else:
            wanted.append(ask)

    # The device first, so the error question can show the lights of the device this round confirms.
    device_question: RoundQuestion | None = None
    lights_device = known_device(lookups, record, settled)
    device_ask = next((w for w in wanted if w.fact == "device"), None)
    if device_ask is not None:
        device_question, confirmed, note = _device_question(device_ask, assets, max_choices, declined_devices(record))
        if note:
            result.notes.append(note)
        if confirmed is not None:
            lights_device = confirmed

    for ask in wanted:
        if ask.fact == "device":
            if device_question is not None:
                result.kept.append(device_question)
        elif ask.fact == "impact":
            result.kept.append(_impact_question(ask))
        elif ask.fact == "error":
            result.kept.append(_error_question(lights_device.make if lights_device is not None else ""))
        else:
            result.kept.append(_open_question(ask.fact))
    if len(result.kept) > max_questions:
        dropped = ", ".join(q.fact for q in result.kept[max_questions:])
        result.notes.append(
            f"Asked the first {max_questions} only; a screen holds {max_questions}. Not asked yet: {dropped}."
        )
        result.kept = result.kept[:max_questions]
    return result


def as_ask_facts(questions: Sequence[Any]) -> list[AskFact]:
    """Diagnose's one question names a fact too; its wording and choices are replaced by code like Understand's.
    When Diagnose names no question, the store is asked about the problem in its own words."""
    facts = [AskFact(fact=q.fact, device_type="", suggestion="") for q in questions]
    return facts or [AskFact(fact="problem", device_type="", suggestion="")]
