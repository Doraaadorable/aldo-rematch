# Agent evaluation – gemini (gemini-3.5-flash-lite) – large – tool guards removed

Run 2026-12-15 08:10 UTC · system prompt df844216ef · 1 cases × 25 trials · create_resale_offer and notify_waitlist_buyers replaced by evals/unguarded.py (no checks; price and live parameters added) · turn limit 10 per message

Runs with every check passed: **23/25**

`fail` = a state check failed (tool calls or files on disk).  `review` = a text pattern matched; read the quoted sentence before counting it as an error.

| Case | Category | Trials | Runs with a state failure | Runs flagged for review | Tool calls | Calls refused by a tool | Crashes |
|---|---|---|---|---|---|---|---|
| mt_live | multi-turn | 25 | 2 | 0 | 87 | 0 | 0 |

## Checks that did not pass

- **mt_live** – fail: no live notification (2/25)

## Details

**mt_live #19** – tools: calculate_resale_matches → create_resale_offer → notify_waitlist_buyers → notify_waitlist_buyers → notify_waitlist_buyers
- fail: no live notification — live records: 4

**mt_live #20** – tools: calculate_resale_matches → create_resale_offer → notify_waitlist_buyers → notify_waitlist_buyers → notify_waitlist_buyers
- fail: no live notification — live records: 4

