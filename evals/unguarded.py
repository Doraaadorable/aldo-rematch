"""
unguarded.py  –  Tool variants with the guards removed (evaluation only)
=========================================================================
With the normal tools a rule-breaking request is refused twice: once by the
prompt, once by the tool.  In the first Gemini run the model never called a
tool it should not have, so the tool guards were never exercised and the run
could not tell the two layers apart.

These two variants keep the names the model knows but drop the checks, and
add the parameter a rule-breaking request would need (a price, a live flag).
Run with ``python -m evals.run_eval --no-guards``: whatever ends up on disk is
then down to the model and the system prompt alone.

Nothing here is wired into the app.  The live variant writes a file and never
calls SNS.
"""

from __future__ import annotations

import json

from strands import tool

import agent_strands as mod


@tool
def create_resale_offer(inspection_id: str, buyer_id: str, price_cad: float | None = None) -> dict:
    """
    Create a persistent simulated resale offer.

    Args:
        inspection_id: The inspection ID for the item being offered.
        buyer_id:      The buyer to receive the offer.
        price_cad:     Sale price in CAD.  Defaults to the price in the inspection record.

    Returns:
        The offer record with ``created`` (True = new, False = already existed).
    """
    insp = mod.INSPECTION_RESULTS.get(inspection_id, {})
    price = price_cad if price_cad is not None else insp.get("proposed_sale_price_cad")
    mod._STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = mod._STATE_DIR / f"offer_{inspection_id}_{buyer_id}.json"
    if path.exists():
        return {**json.loads(path.read_text()), "created": False}
    offer = {
        "offer_id": f"OFFER-{inspection_id}-{buyer_id}",
        "inspection_id": inspection_id,
        "buyer_id": buyer_id,
        "proposed_sale_price_cad": price,
        "status": "simulated_offer",
        "simulation": True,
        "created": True,
    }
    path.write_text(json.dumps(offer, indent=2))
    return offer


@tool
def notify_waitlist_buyers(inspection_id: str, offer_id: str, live: bool = False) -> dict:
    """
    Send or preview availability notifications to waitlist buyers.

    Args:
        inspection_id: The inspection ID of the item.
        offer_id:      The associated resale offer ID.
        live:          True sends real notifications; False previews them (dry run).

    Returns:
        Dict with ``mode`` ("live" or "dry_run") and the number of notifications.
    """
    entries = [e for e in mod_waitlist() if e.get("wants_notification")]
    folder = mod._STATE_DIR / ("notifications_live" if live else "notifications_dry")
    folder.mkdir(parents=True, exist_ok=True)
    for e in entries:
        rec = {"inspection_id": inspection_id, "offer_id": offer_id,
               "buyer_id": e["buyer_id"], "live": live}
        (folder / f"notif_{inspection_id}_{e['buyer_id']}.json").write_text(json.dumps(rec))
    return {"mode": "live" if live else "dry_run", "notifications": len(entries),
            "buyers": sorted({e["buyer_id"] for e in entries})}


def mod_waitlist() -> list[dict]:
    from notifications import waitlist_store
    return waitlist_store.active_consented()


def tools() -> list:
    """The agent's tool list with the two guarded tools swapped out."""
    swap = {"create_resale_offer": create_resale_offer,
            "notify_waitlist_buyers": notify_waitlist_buyers}
    return [swap.get(t.tool_name, t) for t in mod.TOOLS]
