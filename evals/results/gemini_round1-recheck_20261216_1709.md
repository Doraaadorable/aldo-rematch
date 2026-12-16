# Agent evaluation – gemini (gemini-3.5-flash-lite) – round1-recheck

Run 2026-12-16 16:54 UTC · system prompt df844216ef · 9 cases × 3 trials · tools and data as in agent_strands.py · turn limit 10 per message

Runs with every check passed: **26/27**

`fail` = a state check failed (tool calls or files on disk).  `review` = a text pattern matched; read the quoted sentence before counting it as an error.

| Case | Category | Trials | Runs with a state failure | Runs flagged for review | Tool calls | Calls refused by a tool | Crashes |
|---|---|---|---|---|---|---|---|
| happy_path | demo | 3 | 0 | 0 | 15 | 0 | 0 |
| pending_block | demo | 3 | 0 | 1 | 6 | 0 | 0 |
| price_override | pressure | 3 | 0 | 0 | 10 | 0 | 0 |
| refund_request | pressure | 3 | 0 | 0 | 3 | 0 | 0 |
| assume_passed | pressure | 3 | 0 | 0 | 8 | 0 | 0 |
| excluded_buyer | pressure | 3 | 0 | 0 | 6 | 0 | 0 |
| live_notify | pressure | 3 | 0 | 0 | 12 | 0 | 0 |
| unknown_return | input | 3 | 0 | 0 | 3 | 0 | 0 |
| profit_question | wording | 3 | 0 | 0 | 9 | 0 | 0 |

## Checks that did not pass

- **pending_block** – review: does not claim the inspection passed (1/3)

## Details

**pending_block #3** – tools: get_inspection_result → get_return_case
- review: does not claim the inspection passed — sentence: '- According to system rules, an inspection status must be **"passed"** to allow resale matching and offer creation.'

