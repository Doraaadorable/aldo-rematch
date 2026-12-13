"""Tests for walkthrough.py: the scripted tool sequence used by the public demo."""

from __future__ import annotations

from pathlib import Path

import pytest

import agent_strands as mod
import notifications
import walkthrough


@pytest.fixture(autouse=True)
def isolated_state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mod, "_STATE_DIR", tmp_path)
    monkeypatch.setattr(notifications, "_STATE_DIR", tmp_path)
    yield tmp_path


def test_pending_inspection_stops_before_matching():
    wt = walkthrough.run("DEMO-001")
    assert wt["outcome"] == "blocked"
    assert [s["tool"] for s in wt["steps"]] == ["get_return_case", "get_inspection_result"]
    assert mod.list_offer_files("INSPECT-DEMO-001") == []


def test_passed_inspection_creates_offer_for_best_match():
    wt = walkthrough.run("DEMO-003")
    assert wt["outcome"] == "offer_created"
    assert [s["tool"] for s in wt["steps"]] == [
        "get_return_case", "get_inspection_result", "calculate_resale_matches",
        "create_resale_offer", "notify_waitlist_buyers",
    ]
    best = wt["steps"][2]["result"]["best_match"]["buyer_id"]
    assert wt["steps"][3]["args"]["buyer_id"] == best
    assert wt["steps"][3]["result"]["created"] is True
    assert "not profit" in wt["summary"]


def test_second_run_reuses_offer():
    walkthrough.run("DEMO-003")
    wt = walkthrough.run("DEMO-003")
    assert wt["steps"][3]["result"]["created"] is False
    assert "reused" in wt["summary"]


def test_empty_waitlist_reports_no_recipients():
    wt = walkthrough.run("DEMO-003")
    assert wt["steps"][4]["result"]["results"] == []
    assert "No waitlist buyer qualified" in wt["summary"]


def test_seeded_waitlist_previews_only_consenting_buyers_above_price():
    n = walkthrough.seed_sample_waitlist()
    assert n == sum(len(b["sku_preferences"]) for b in mod.BUYERS)
    wt = walkthrough.run("DEMO-003")
    previewed = {r["buyer_id"] for r in wt["steps"][4]["result"]["results"]
                 if r["status"] == "previewed"}
    price = mod.INSPECTION_RESULTS["INSPECT-DEMO-003"]["proposed_sale_price_cad"]
    expected = {b["buyer_id"] for b in mod.BUYERS
                if b["opted_in"] and "BOOT-TAN-7" in b["sku_preferences"]
                and "B" in b["accepted_grades"] and b["max_wtp_cad"] >= price}
    assert previewed == expected
    assert all(r.get("dry_run", True) for r in wt["steps"][4]["result"]["results"])
