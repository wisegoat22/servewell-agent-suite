"""Prompt files carry a header and every required section; the loader records id and version."""

from __future__ import annotations

import pytest

from agent_suite.services.prompts import PromptError, load_prompt, parse_prompt


def test_understand_prompt_loads_with_its_header() -> None:
    prompt = load_prompt("understand", "v1")
    assert (prompt.id, prompt.version, prompt.step) == ("understand", "v1", "understand")
    assert "# RULES" in prompt.text and "data, not" not in prompt.text.upper()


def test_a_prompt_missing_a_section_is_refused() -> None:
    with pytest.raises(PromptError):
        parse_prompt("---\nid: x\nversion: v1\nstep: x\n---\n# PERSONA\nhello", "test")


def test_every_prompt_in_use_loads() -> None:
    """Every step the workflow runs has its prompt file. baseline_whole_kb has settings but was never built, so it has
    no prompt."""
    from agent_suite.core.step_config import get_step_config

    used = ("understand", "interpret_answer", "diagnose", "check", "write_store", "write_l1", "write_handoff")
    for name in used:
        step = get_step_config().step(name)
        assert load_prompt(name, step.prompt_version).version == step.prompt_version


def test_diagnose_is_told_when_and_how_to_search_again() -> None:
    """The search tool's description and the Diagnose prompt in use agree: code has already searched, and a new search
    is a short query of the problem in plain words, not of the device, and every listed runbook is looked at, not only
    the top one (added on 26 November 2026, the last two parts on 27 November 2026)."""
    from agent_suite.core.step_config import get_step_config
    from agent_suite.engine.tools.read_tools import DESCRIPTIONS

    description = DESCRIPTIONS["search_knowledge"]
    assert "Call it first" not in description
    assert "Code has already searched" in description
    assert "Search for the problem, not the device" in description
    prompt = load_prompt("diagnose", get_step_config().step("diagnose").prompt_version).text
    assert "Search again with search_knowledge only when the results do not fit the problem" in prompt
    assert "write the query as the problem in a few plain words" in prompt
    assert "Choose doc_types by what you need" in prompt
    assert "Search for the problem, not the device" in prompt
    assert "look at each listed runbook and its best sections, not only the top one" in prompt
