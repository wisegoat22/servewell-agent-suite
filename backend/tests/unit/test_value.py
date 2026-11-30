"""The comparison with the manual process."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent_suite.config import get_settings
from agent_suite.evaluation.value import ValueSettingsError, comparison

MEASURED = {"first_reply_seconds": 60.0, "model_cost_per_ticket": 0.34, "tokens_per_ticket": 80000.0}


def settings_file() -> Path:
    return get_settings().config_dir / "value_assumptions.yaml"


def test_computed_from_the_settings_file_with_placeholders_marked() -> None:
    result = comparison(settings_file(), MEASURED)
    middle = result["per_1000"]["middle"]
    # 150 pilot tickets: 75 fixed save 13 minutes each, 75 handovers save 4 each; 37.5 escalations save 10 each.
    assert middle["l1_minutes_saved"] == 75 * 13 + 75 * 4
    assert middle["l2_minutes_saved"] == 375.0
    assert middle["running_cost_usd"] == 340.0  # 0.34 dollars on every one of 1,000 tickets
    assert middle["value_usd"] == round(1275 * 5 / 60 + 375 * 12 / 60 - 340, 2)  # negative, and shown as it is
    assert middle["without_downtime"] and middle["downtime_avoided_usd"] is None  # not set: not estimated
    assert result["illustration_only"] and "L1 cost per hour, in US dollars" in result["placeholders"]
    assert result["one_ticket"][0]["agent_label"] == "measured"


def test_shares_that_add_up_to_more_than_one_are_refused(tmp_path: Path) -> None:
    data = yaml.safe_load(settings_file().read_text(encoding="utf-8"))
    data["assumptions"]["store_fix_share"]["cases"]["high"] = 0.8
    path = tmp_path / "value.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueSettingsError):
        comparison(path, MEASURED)


def test_downtime_counts_once_its_figures_are_set(tmp_path: Path) -> None:
    data = yaml.safe_load(settings_file().read_text(encoding="utf-8"))
    for key, value in (("stops_sales_share", 0.5), ("revenue_per_store_hour", 120)):
        data["assumptions"][key]["cases"]["middle"] = value
    path = tmp_path / "value.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    middle = comparison(path, MEASURED)["per_1000"]["middle"]
    assert not middle["without_downtime"]
    assert middle["downtime_avoided_usd"] == round(150 * 0.5 * (37.5 - 1) * 2, 2)
