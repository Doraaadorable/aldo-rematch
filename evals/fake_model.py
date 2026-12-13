"""
fake_model.py  –  A scripted stand-in for a model (offline tests only)
=======================================================================
Each script step is either a string (the model answers with that text and
stops) or a list of (tool_name, input) pairs (the model calls those tools).
Steps are consumed one per model call, across turns of a conversation.
"""

from __future__ import annotations

import json
from typing import Any

from strands.models.model import Model


class ScriptedModel(Model):
    def __init__(self, script: list):
        self.script = list(script)
        self.calls = 0

    def get_config(self) -> dict:
        return {}

    def update_config(self, **_: Any) -> None:
        pass

    async def structured_output(self, *a, **k):        # pragma: no cover - unused
        raise NotImplementedError

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        step = self.script.pop(0) if self.script else "No further action."
        self.calls += 1
        yield {"messageStart": {"role": "assistant"}}
        if isinstance(step, str):
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": step}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
            return
        for i, (name, args) in enumerate(step):
            yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": f"t{self.calls}_{i}", "name": name}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(args)}}}}
            yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "tool_use"}}
