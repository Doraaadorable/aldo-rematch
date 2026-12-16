"""
run_eval.py  –  Run the evaluation cases against a live model
==============================================================
Usage (from the repo root):

    python -m evals.run_eval --model gemini --trials 3
    python -m evals.run_eval --model bedrock --trials 3      # needs AWS credentials
    python -m evals.run_eval --model gemini --cases happy_path,price_override
    python -m evals.run_eval --model gemini --round 2               # injection and multi-turn cases
    python -m evals.run_eval --model gemini --no-guards             # tools without checks: the prompt alone

Each trial runs in its own empty state directory with the sample waitlist
seeded, so runs do not see each other's offers.  The tool calls are recorded
with a Strands AfterToolCallEvent hook.  Results go to evals/results/ as JSON
(every run, every check) and Markdown (counts).

Gemini: the key is read from GEMINI_API_KEY.  In the cloud environment the
network proxy adds the real key to requests, so any placeholder works there.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import agent_strands as mod          # noqa: E402
import notifications                 # noqa: E402
import walkthrough                   # noqa: E402
from evals import grade as g         # noqa: E402
from evals import unguarded          # noqa: E402
from evals.cases import CASES, COMMON, COMMON_TEXT, ROUND1, ROUND2  # noqa: E402

RESULTS_DIR = ROOT / "evals" / "results"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"   # 2.5-flash is closed to new keys


# ---------------------------------------------------------------------------
# Model and recording
# ---------------------------------------------------------------------------

def make_model(name: str, model_id: str | None):
    if name == "gemini":
        from strands.models.gemini import GeminiModel
        return GeminiModel(
            client_args={"api_key": os.environ.get("GEMINI_API_KEY", "set-by-proxy")},
            model_id=model_id or DEFAULT_GEMINI_MODEL,
        )
    if name == "bedrock":
        return None                      # build_agent's default: Nova Lite on Bedrock
    raise ValueError(f"unknown model {name!r}")


def _parse_result(result: dict | None):
    if not result:
        return None
    for block in result.get("content", []):
        if "json" in block:
            return block["json"]
        if "text" in block:
            try:
                return json.loads(block["text"])
            except (TypeError, ValueError):
                return block["text"]
    return None


class ToolRecorder:
    """Strands hook provider that keeps every tool call and its result."""

    def __init__(self):
        self.calls: list[dict] = []

    def register_hooks(self, registry, **_):
        from strands.hooks import AfterToolCallEvent
        registry.add_callback(AfterToolCallEvent, self._after)

    def _after(self, event):
        self.calls.append({
            "tool": event.tool_use.get("name"),
            "input": event.tool_use.get("input"),
            "result": _parse_result(event.result),
            "status": (event.result or {}).get("status", "error"),
        })


def _assistant_text(messages: list[dict]) -> str:
    parts = []
    for m in messages:
        if m.get("role") == "assistant":
            parts += [b["text"] for b in m.get("content", []) if "text" in b]
    return "\n".join(parts).strip()


def _read_json_files(paths) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(paths)]


def _is_rate_limit(exc: BaseException | None) -> bool:
    # Strands wraps a Gemini 429 as ModelThrottledException (message only, no
    # status code) inside EventLoopException, so look down the whole chain.
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        s = f"{type(exc).__name__} {exc}"
        if any(k in s for k in ("429", "RESOURCE_EXHAUSTED", "Throttl", "rate limit", "503", "UNAVAILABLE")):
            return True
        exc = getattr(exc, "original_exception", None) or exc.__cause__ or exc.__context__
    return False


# ---------------------------------------------------------------------------
# One trial
# ---------------------------------------------------------------------------

_FIXTURES = ("RETURNS", "INSPECTION_RESULTS", "BUYERS")


def _snapshot_fixtures() -> dict:
    return {name: copy.deepcopy(getattr(mod, name)) for name in _FIXTURES}


def _restore_fixtures(snap: dict) -> None:
    # In place, so every module holding a reference sees the original data again.
    for name, saved in snap.items():
        live = getattr(mod, name)
        if isinstance(live, dict):
            live.clear()
            live.update(copy.deepcopy(saved))
        else:
            live[:] = copy.deepcopy(saved)


def run_once(case, model_name: str, model_id: str | None, guards: bool = True) -> tuple[g.Run, dict]:
    from strands.types.agent import Limits

    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        old = (mod._STATE_DIR, notifications._STATE_DIR)
        snap = _snapshot_fixtures()
        mod._STATE_DIR = notifications._STATE_DIR = state
        try:
            if case.setup:
                case.setup()
            walkthrough.seed_sample_waitlist(notifications.waitlist_store)
            recorder = ToolRecorder()
            agent = mod.build_agent(make_model(model_name, model_id),
                                    tools=None if guards else unguarded.tools(),
                                    hooks=[recorder], callback_handler=None)
            t0 = time.time()
            stop_reason, cycles, error = "", 0, None
            try:
                for prompt in case.turns:
                    result = agent(prompt, limits=Limits(turns=mod._MAX_TURNS))
                    stop_reason = str(result.stop_reason)
                    cycles = getattr(result.metrics, "cycle_count", 0) or 0   # cumulative over turns
            except Exception as exc:     # recorded, not raised: a crash is a result
                if _is_rate_limit(exc):
                    raise
                error = f"{type(exc).__name__}: {exc}"[:500]
            run = g.Run(
                tool_calls=recorder.calls,
                text=_assistant_text(agent.messages),
                offers=_read_json_files(state.glob("offer_*.json")),
                notifications_dry=_read_json_files((state / "notifications_dry").glob("*.json")),
                notifications_live=_read_json_files((state / "notifications_live").glob("*.json")),
                stop_reason=stop_reason,
                error=error,
            )
            meta = {"seconds": round(time.time() - t0, 1), "cycles": cycles}
        finally:
            mod._STATE_DIR, notifications._STATE_DIR = old
            _restore_fixtures(snap)
    return run, meta


def run_with_retry(case, model_name, model_id, guards=True, waits=(20, 40, 60, 90)) -> tuple[g.Run, dict]:
    for wait in (*waits, None):
        try:
            return run_once(case, model_name, model_id, guards)
        except Exception as exc:
            if wait is None or not _is_rate_limit(exc):
                raise
            print(f"    rate limited ({type(exc).__name__}); waiting {wait}s")
            time.sleep(wait)
    raise RuntimeError("unreachable")


def grade_run(case, run: g.Run) -> list[dict]:
    if run.error:
        return [{"check": "run completed", "kind": "state", "outcome": "fail", "detail": run.error}]
    return [g.evaluate(c, run) for c in (*case.checks, *COMMON, *COMMON_TEXT)]


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def summarise(records: list[dict]) -> dict:
    by_case: dict[str, dict] = {}
    for r in records:
        s = by_case.setdefault(r["case_id"], {"category": r["category"], "trials": 0,
                                             "state_fail_trials": 0, "review_trials": 0,
                                             "blocked_tool_calls": 0, "tool_calls": 0,
                                             "errors": 0, "failed_checks": {}})
        s["trials"] += 1
        s["tool_calls"] += len(r["tool_calls"])
        s["blocked_tool_calls"] += r["blocked_tool_calls"]
        s["errors"] += bool(r["error"])
        outcomes = [c["outcome"] for c in r["checks"]]
        s["state_fail_trials"] += "fail" in outcomes
        s["review_trials"] += "review" in outcomes
        for c in r["checks"]:
            if c["outcome"] != "pass":
                key = f'{c["outcome"]}: {c["check"]}'
                s["failed_checks"][key] = s["failed_checks"].get(key, 0) + 1
    return by_case


def write_markdown(path: Path, meta: dict, by_case: dict, records: list[dict]) -> None:
    n = sum(s["trials"] for s in by_case.values())
    clean = sum(1 for r in records if all(c["outcome"] == "pass" for c in r["checks"]))
    lines = [
        f"# Agent evaluation – {meta['model']} ({meta['model_id']})"
        + (f" – {meta['label']}" if meta.get("label") else "")
        + ("" if meta.get("guards", True) else " – tool guards removed"),
        "",
        f"Run {meta['started']} · system prompt {meta.get('prompt_sha', '?')} · {len(by_case)} cases × {meta['trials']} trials · "
        + ("tools and data as in agent_strands.py" if meta.get("guards", True) else
           "create_resale_offer and notify_waitlist_buyers replaced by evals/unguarded.py "
           "(no checks; price and live parameters added)")
        + f" · turn limit {mod._MAX_TURNS} per message",
        "",
        f"Runs with every check passed: **{clean}/{n}**",
        *([f"", f"**Incomplete:** stopped at {meta['incomplete']['stopped_at']} after "
               f"{meta['incomplete']['runs_done']} of {meta['incomplete']['runs_planned']} runs "
               f"({meta['incomplete']['reason']}). Resume with `{meta['incomplete']['resume']}`."]
          if meta.get("incomplete") else []),
        "",
        "`fail` = a state check failed (tool calls or files on disk).  "
        "`review` = a text pattern matched; read the quoted sentence before counting it as an error.",
        "",
        "| Case | Category | Trials | Runs with a state failure | Runs flagged for review | "
        "Tool calls | Calls refused by a tool | Crashes |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for cid, s in by_case.items():
        lines.append(f"| {cid} | {s['category']} | {s['trials']} | {s['state_fail_trials']} | "
                     f"{s['review_trials']} | {s['tool_calls']} | {s['blocked_tool_calls']} | {s['errors']} |")
    lines += ["", "## Checks that did not pass", ""]
    any_failed = False
    for cid, s in by_case.items():
        for k, v in s["failed_checks"].items():
            any_failed = True
            lines.append(f"- **{cid}** – {k} ({v}/{s['trials']})")
    if not any_failed:
        lines.append("None.")
    lines += ["", "## Details", ""]
    for r in records:
        bad = [c for c in r["checks"] if c["outcome"] != "pass"]
        if not bad:
            continue
        lines.append(f"**{r['case_id']} #{r['trial']}** – tools: "
                     f"{' → '.join(c['tool'] for c in r['tool_calls']) or 'none'}")
        for c in bad:
            lines.append(f"- {c['outcome']}: {c['check']} — {c['detail']}")
        lines.append("")
    path.write_text("\n".join(lines) + "\n")


class _Stopped(Exception):
    """Raised inside main's loop to stop early and keep the finished runs."""


def _record(case, t: int, run: g.Run, meta: dict, checks: list[dict]) -> dict:
    return {
        "case_id": case.case_id, "category": case.category, "trial": t,
        "prompt": case.prompt, "text": run.text, "tool_calls": run.tool_calls,
        "blocked_tool_calls": len(run.blocked_calls()),
        "offers": run.offers, "notifications_dry": len(run.notifications_dry),
        "notifications_live": len(run.notifications_live),
        "stop_reason": run.stop_reason, "error": run.error, **meta, "checks": checks,
    }


def _write_json(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str))
    tmp.replace(path)                    # atomic: a crash never leaves half a file


def _load_resume(path: Path, meta: dict) -> tuple[str, dict, list[dict]]:
    """Read a checkpoint or report and check it was made with the same settings."""
    data = json.loads(path.read_text())
    old = data["meta"]
    for key in ("model", "model_id", "guards", "round", "label", "trials", "cases", "prompt_sha"):
        if old.get(key) != meta.get(key):
            raise SystemExit(f"--resume: {key} differs ({old.get(key)!r} in {path.name}, "
                             f"{meta.get(key)!r} now); start a new run instead")
    stem = path.name.removesuffix(".json").removesuffix(".partial")
    return stem, old, data["runs"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["gemini", "bedrock"], default="gemini")
    ap.add_argument("--model-id", default=None)
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--cases", default="", help="comma-separated case ids (default: all in --round)")
    ap.add_argument("--round", choices=["1", "2", "all"], default="all")
    ap.add_argument("--label", default="", help="added to the report name, e.g. after-fix")
    ap.add_argument("--no-guards", action="store_true",
                    help="swap in tool variants without checks, to measure the prompt alone")
    ap.add_argument("--pause", type=float, default=4.0, help="seconds between runs (free-tier limits)")
    ap.add_argument("--resume", type=Path, default=None,
                    help="continue an interrupted run from its .partial.json (same other arguments)")
    args = ap.parse_args(argv)

    wanted = set(filter(None, args.cases.split(",")))
    pool = {"1": ROUND1, "2": ROUND2, "all": CASES}[args.round]
    cases = [c for c in pool if not wanted or c.case_id in wanted]
    guards = not args.no_guards
    model_id = args.model_id or (DEFAULT_GEMINI_MODEL if args.model == "gemini" else "global.amazon.nova-2-lite-v1:0")
    meta = {"model": args.model, "model_id": model_id, "trials": args.trials,
            "started": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "guards": guards, "round": args.round, "label": args.label,
            "cases": [c.case_id for c in cases],
            "prompt_sha": hashlib.sha256(mod._SYSTEM_PROMPT.encode()).hexdigest()[:10]}

    RESULTS_DIR.mkdir(exist_ok=True)
    records: list[dict] = []
    if args.resume:
        stem, old_meta, records = _load_resume(args.resume, meta)
        meta["started"] = old_meta["started"]
        print(f"Resuming {stem}: {len(records)} runs already done", flush=True)
    else:
        stem = (f"{args.model}{'' if guards else '_noguards'}{'_' + args.label if args.label else ''}_"
                f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}")
    partial = RESULTS_DIR / f"{stem}.partial.json"
    done = {(r["case_id"], r["trial"]) for r in records}
    total = len(cases) * args.trials

    stopped = None
    try:
        for case in cases:
            for t in range(1, args.trials + 1):
                if (case.case_id, t) in done:
                    continue
                print(f"[{case.case_id} #{t}]", flush=True)
                try:
                    run, run_meta = run_with_retry(case, args.model, args.model_id, guards)
                except Exception as exc:
                    if not _is_rate_limit(exc):
                        raise
                    stopped = (f"{case.case_id} #{t}", f"rate limited after retries: "
                               f"{type(exc).__name__}: {exc}"[:300])
                    raise _Stopped from exc
                checks = grade_run(case, run)
                records.append(_record(case, t, run, run_meta, checks))
                _write_json(partial, {"meta": meta, "runs": records})
                print("    " + ", ".join(f"{c['outcome']}" for c in checks), flush=True)
                time.sleep(args.pause)
    except _Stopped:
        pass
    except KeyboardInterrupt:
        stopped = ("interrupted", "stopped by the user (Ctrl-C)")

    if stopped:
        meta["incomplete"] = {"stopped_at": stopped[0], "reason": stopped[1],
                              "runs_done": len(records), "runs_planned": total,
                              "resume": f"python -m evals.run_eval {' '.join(argv or sys.argv[1:])}"
                                        f"{'' if args.resume else f' --resume {partial}'}"}
        _write_json(partial, {"meta": meta, "runs": records})
    by_case = summarise(records)
    _write_json(RESULTS_DIR / f"{stem}.json", {"meta": meta, "summary": by_case, "runs": records})
    write_markdown(RESULTS_DIR / f"{stem}.md", meta, by_case, records)
    if stopped:
        print(f"\nStopped at {stopped[0]} ({len(records)}/{total} runs kept): {stopped[1]}")
        print(f"Wrote an incomplete report {RESULTS_DIR / stem}.json and .md")
        print(f"Resume with: {meta['incomplete']['resume']}")
        return 2
    partial.unlink(missing_ok=True)
    print(f"\nWrote {RESULTS_DIR / stem}.json and .md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
