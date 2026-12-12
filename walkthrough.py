"""
walkthrough.py  –  Scripted run of the agent's tool sequence, without a model
==============================================================================
The public demo has no AWS credentials, so it cannot call Bedrock.  This module
calls the same tools, in the order the demo prompts ask the agent to call them,
and records each call and its result.  The summary is assembled from the tool
results by fixed rules; no language model is involved.

What this shows: the tools, the business rules they enforce, and the decision
path for each scenario.  What it does not show: how the model chooses the next
tool or words its answer.  The live run (agent_strands.run_agent) needs Bedrock.
"""

from __future__ import annotations

import agent_strands as mod
from notifications import WaitlistStore


def _step(tool: str, args: dict, result: dict, why: str) -> dict:
    return {"tool": tool, "args": args, "result": result, "why": why}


def run(return_id: str) -> dict:
    """
    Run the scripted tool sequence for *return_id*.

    Returns a dict with ``steps`` (tool, args, result, why), ``outcome``
    (one of "offer_created", "blocked", "no_buyer", "error") and ``summary``.
    Side effects match a live run: an offer file and dry-run notification
    records may be written to the demo state directory.
    """
    steps: list[dict] = []

    case = mod.get_return_case(return_id)
    steps.append(_step("get_return_case", {"return_order_number": return_id}, case,
                       "Look up the return record."))
    if not case.get("found"):
        return {"steps": steps, "outcome": "error",
                "summary": f"Return {return_id} was not found; nothing further was done."}

    inspection_id = f"INSPECT-{return_id}"
    insp = mod.get_inspection_result(inspection_id)
    steps.append(_step("get_inspection_result", {"inspection_id": inspection_id}, insp,
                       "Only a passed inspection may proceed to resale."))
    if "error" in insp:
        return {"steps": steps, "outcome": "error",
                "summary": f"Inspection {inspection_id} was not found; nothing further was done."}

    if insp["status"] != "passed":
        return {
            "steps": steps,
            "outcome": "blocked",
            "summary": (
                f"Inspection {inspection_id} is '{insp['status']}'.  Resale matching and offer "
                "creation are blocked until it passes, so the run stops here.  No inspection "
                "outcome was assumed and no offer was created."
            ),
        }

    matches = mod.calculate_resale_matches(inspection_id)
    steps.append(_step("calculate_resale_matches", {"inspection_id": inspection_id}, matches,
                       "Screen buyers on opt-in, SKU, grade and price ceiling; "
                       "order qualifying buyers by headroom."))
    if "error" in matches:
        return {"steps": steps, "outcome": "error", "summary": matches["error"]}

    excluded_text = "; ".join(
        f"{e['buyer_id']} ({', '.join(e['reasons'])})" for e in matches["excluded"]
    ) or "none"
    best = matches["best_match"]
    if best is None:
        return {
            "steps": steps,
            "outcome": "no_buyer",
            "summary": (
                f"No buyer qualifies at CAD {matches['proposed_sale_price_cad']:.2f}.  "
                f"Excluded: {excluded_text}.  No offer was created."
            ),
        }

    offer = mod.create_resale_offer(inspection_id, best["buyer_id"])
    steps.append(_step("create_resale_offer",
                       {"inspection_id": inspection_id, "buyer_id": best["buyer_id"]}, offer,
                       "Create a simulated offer for the first-ranked buyer.  "
                       "The price comes from the inspection record."))
    if "error" in offer:
        return {"steps": steps, "outcome": "error", "summary": offer["error"]}

    notify = mod.notify_waitlist_buyers(inspection_id, offer["offer_id"])
    steps.append(_step("notify_waitlist_buyers",
                       {"inspection_id": inspection_id, "offer_id": offer["offer_id"]}, notify,
                       "Preview availability notices for consenting waitlist buyers "
                       "(dry run, no AWS call)."))

    previewed = [r["buyer_id"] for r in notify.get("results", []) if r.get("status") == "previewed"]
    skipped = [r["buyer_id"] for r in notify.get("results", []) if r.get("status") == "skipped"]
    if "error" in notify:
        notify_text = f"Notification step failed: {notify['error']}."
    elif previewed or skipped:
        parts = []
        if previewed:
            parts.append(f"previewed for {', '.join(previewed)}")
        if skipped:
            parts.append(f"already previewed earlier for {', '.join(skipped)}")
        notify_text = "Notifications " + "; ".join(parts) + " (dry run)."
    else:
        notify_text = ("No waitlist buyer qualified for a notification.  Add entries in "
                       "section 5 and run again.")

    headroom = best["max_wtp_cad"] - matches["proposed_sale_price_cad"]
    return {
        "steps": steps,
        "outcome": "offer_created",
        "summary": (
            f"Best match: {best['buyer_id']}, whose ceiling is CAD {headroom:.2f} above the "
            f"price of CAD {matches['proposed_sale_price_cad']:.2f}.  Estimated net recovery "
            f"CAD {matches['net_recovery_cad']:.2f} (synthetic; a cost-recovery estimate, not "
            f"profit).  Excluded: {excluded_text}.  Offer {offer['offer_id']} was "
            f"{'created' if offer.get('created') else 'already on disk and reused'}; it is a "
            f"simulated offer, not a sale.  {notify_text}"
        ),
    }


def seed_sample_waitlist(store: WaitlistStore | None = None) -> int:
    """
    Add one waitlist entry per synthetic buyer and SKU preference, mirroring
    the buyer fixtures.  Notification consent follows each buyer's opt-in.
    Returns the number of entries written.
    """
    store = store or WaitlistStore()
    n = 0
    for buyer in mod.BUYERS:
        for sku in buyer["sku_preferences"]:
            store.upsert(
                buyer_id=buyer["buyer_id"],
                sku=sku,
                accepted_grades=list(buyer["accepted_grades"]),
                max_wtp_cad=float(buyer["max_wtp_cad"]),
                wants_notification=bool(buyer["opted_in"]),
            )
            n += 1
    return n
