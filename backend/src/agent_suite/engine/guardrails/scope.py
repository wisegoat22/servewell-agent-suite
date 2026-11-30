"""Code checks on the ticket's facts: the asset check, unknown systems and the tested scope."""

from __future__ import annotations

from agent_suite.domain.models import Asset, AssetCheck

ASSET_TYPE_FAMILY = {
    "Receipt Printer": "receipt_printer",
    "POS Terminal": "pos_terminal",
    "Network Router": "network",
    "Self-Order Kiosk": "kiosk",
    "Soft Serve Machine": "soft_serve",
}
ASSET_TYPE_CATEGORY = {
    "Receipt Printer": "Printers",
    "POS Terminal": "POS",
    "Network Router": "Wi-Fi / Network",
    "Self-Order Kiosk": "Kiosks",
    "Soft Serve Machine": "Soft Serve",
}
CATEGORY_ASSET_TYPES = {
    "Printers": {"Receipt Printer"},
    "POS": {"POS Terminal", "Receipt Printer"},
    "Wi-Fi / Network": {"Network Router"},
    "Kiosks": {"Self-Order Kiosk"},
    "Soft Serve": {"Soft Serve Machine"},
}
FAMILY_ASSET_TYPE = {family: asset_type for asset_type, family in ASSET_TYPE_FAMILY.items()}
TESTED_FAMILY = "receipt_printer"
PRINTER_SUBCATEGORY_IN_POS = "Printer Integration"


def is_printer_ticket(category: str, subcategory: str) -> bool:
    """The tested scope in the data: category Printers, plus category POS with subcategory Printer Integration."""
    return category == "Printers" or (category == "POS" and subcategory == PRINTER_SUBCATEGORY_IN_POS)


def check_asset(asset_id: str, asset: Asset | None, store_id: str, category: str) -> AssetCheck:
    """An asset passes when it exists, belongs to the ticket's store and is of a type the category allows."""
    if not asset_id:
        return AssetCheck(
            asset_id="", exists=False, same_store=False, right_type=False, valid=False, reason="No asset id."
        )
    if asset is None:
        return AssetCheck(
            asset_id=asset_id,
            exists=False,
            same_store=False,
            right_type=False,
            valid=False,
            reason="The asset id is not in the asset list.",
        )
    same_store = asset.store_id == store_id
    allowed = CATEGORY_ASSET_TYPES.get(category)
    right_type = allowed is None or asset.asset_type in allowed
    reasons = []
    if not same_store:
        reasons.append(f"The asset belongs to another store ({asset.store_id}).")
    if not right_type:
        reasons.append(f"A {asset.asset_type} does not fit the category {category}.")
    return AssetCheck(
        asset_id=asset_id,
        exists=True,
        same_store=same_store,
        right_type=right_type,
        valid=same_store and right_type,
        reason=" ".join(reasons) or "The asset exists, belongs to this store and fits the category.",
    )


def only_till(assets: list[Asset]) -> str:
    """The store's POS terminal, when it has exactly one. The asset data does not say which till a printer is
    connected to, so an action on a till is offered only when there is no doubt which one it is."""
    tills = [a.asset_id for a in assets if a.asset_type == "POS Terminal"]
    return tills[0] if len(tills) == 1 else ""


def unknown_systems(names: list[str], known: set[str]) -> list[str]:
    """System names the data has no record of. Matching ignores case, spaces and hyphens."""

    def squash(text: str) -> str:
        return text.lower().replace(" ", "").replace("-", "")

    known_squashed = {squash(k) for k in known}
    return sorted({n for n in names if n.strip() and squash(n) not in known_squashed})
