"""Diagnose is told the spec sheet of the printer's make. The makes come from the asset data as they are written."""

from __future__ import annotations

import csv

from agent_suite.config import get_settings
from agent_suite.domain.models import Asset
from agent_suite.engine.nodes.diagnose import spec_sheet_for_device


def device(make: str, kind: str = "Receipt Printer") -> Asset:
    return Asset(
        asset_id="PRN-0048-P1",
        store_id="SW-0048",
        asset_type=kind,
        make=make,
        model=make,
        system_version="v1",
        serial_number="1",
        install_date="",
        last_service_date="",
        warranty_expiry="",
    )


def printer_makes_in_the_data() -> set[str]:
    with (get_settings().pack_dir / "data" / "assets.csv").open(encoding="utf-8", newline="") as f:
        return {row["make"] for row in csv.DictReader(f) if row["asset_type"] == "Receipt Printer"}


def test_every_printer_make_in_the_data_has_a_spec_sheet_that_exists() -> None:
    makes = printer_makes_in_the_data()
    assert makes, "the asset data has no receipt printers"
    for make in makes:
        doc_id = spec_sheet_for_device(device(make))
        assert doc_id, make
        assert any((root / doc_id).exists() for root in get_settings().kb_dirs), (make, doc_id)


def test_the_real_makes_get_their_own_sheet() -> None:
    assert spec_sheet_for_device(device("EpsonTM-T88VI")) == "system-specs/epson-printer.md"
    assert spec_sheet_for_device(device("StarMC Print v2")) == "system-specs/star-printer.md"


def test_no_sheet_for_other_devices_or_unknown_makes() -> None:
    assert spec_sheet_for_device(None) == ""
    assert spec_sheet_for_device(device("FoodTech POS", kind="POS Terminal")) == ""
    assert spec_sheet_for_device(device("Unknown Printer Co")) == ""
