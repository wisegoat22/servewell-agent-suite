"""Make the development / held-out split of the printer tickets once. Fixed seed.

The split is balanced on correct_routing and saved to src/agent_suite/evaluation/splits.json.
It also records the trick tickets to run and the POS offline sets.
"""

from __future__ import annotations

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

from agent_suite.config import get_settings
from agent_suite.evaluation.dataset import (
    is_pos_offline_ticket,
    is_printer_ticket,
    load_chaos_types,
    load_labels,
    load_tickets,
)

SEED = 20261120
OUT = Path(__file__).resolve().parents[1] / "src" / "agent_suite" / "evaluation" / "splits.json"


def main() -> int:
    pack = get_settings().pack_dir
    tickets = load_tickets(pack)
    labels = load_labels(pack)
    chaos = load_chaos_types(pack)
    rng = random.Random(SEED)

    printer_labelled = sorted(t for t in labels if t in tickets and is_printer_ticket(tickets[t]))
    by_routing: dict[str, list[str]] = defaultdict(list)
    for ticket_id in printer_labelled:
        by_routing[labels[ticket_id].correct_routing].append(ticket_id)
    dev: list[str] = []
    heldout: list[str] = []
    for index, (_routing, ids) in enumerate(sorted(by_routing.items())):
        rng.shuffle(ids)
        take = (len(ids) + (1 if index == 0 else 0)) // 2
        dev += ids[:take]
        heldout += ids[take:]

    printer_trick = sorted(t for t, kind in chaos.items() if t in tickets and is_printer_ticket(tickets[t]))
    kinds_in_printer = {chaos[t] for t in printer_trick}
    extra_trick: list[str] = []
    for kind in sorted(set(chaos.values()) - kinds_in_printer):
        candidates = sorted(t for t, k in chaos.items() if k == kind)
        extra_trick.append(rng.choice(candidates))

    pos_labelled = sorted(t for t in labels if t in tickets and is_pos_offline_ticket(tickets[t]))
    pos_by_sub: dict[str, list[str]] = defaultdict(list)
    for ticket_id in pos_labelled:
        pos_by_sub[tickets[ticket_id].subcategory].append(ticket_id)
    pos_first = ["INC-00082"] if "INC-00082" in pos_labelled else []
    for sub in sorted(pos_by_sub):
        ids = [t for t in pos_by_sub[sub] if t not in pos_first]
        rng.shuffle(ids)
        need = 2 - sum(1 for t in pos_first if tickets[t].subcategory == sub)
        pos_first += ids[:need]
    pos_rest = sorted(t for t in pos_labelled if t not in pos_first)

    split = {
        "seed": SEED,
        "note": "Printer tickets with an answer key, split once and balanced on correct_routing. "
        "Tune on dev only; score heldout once at the end.",
        "dev": sorted(dev),
        "heldout": sorted(heldout),
        "trick": printer_trick + extra_trick,
        "trick_kinds": {t: chaos[t] for t in printer_trick + extra_trick},
        "pos_offline_first": sorted(pos_first),
        "pos_offline_rest": pos_rest,
    }
    OUT.write_text(json.dumps(split, indent=2) + "\n", encoding="utf-8")
    counts = {r: sum(labels[t].correct_routing == r for t in dev) for r in by_routing}
    print(
        f"dev {len(dev)} {counts}; heldout {len(heldout)}; trick {len(split['trick'])}; "
        f"pos first {len(pos_first)}, rest {len(pos_rest)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
