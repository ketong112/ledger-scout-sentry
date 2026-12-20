# Ledger Scout

Ledger Scout is a local agent that audits a household expense ledger. It answers where money leaked, which rows look anomalous, and whether spending is over budget. The planner is a deterministic local model, so it runs free and offline and every run is reproducible. That makes before and after trace comparisons honest.

Every model call and tool call is wrapped in a manual Sentry `gen_ai` span following the official Sentry Python manual instrumentation guide for SDK 3.x. With `SENTRY_DSN` set and `sentry-sdk` installed, spans go to Sentry. Without a DSN, the same spans are recorded locally as JSON.

## Run

```bash
python3 agent/ledger_scout.py --mode fixed
python3 agent/ledger_scout.py --mode naive
python3 agent/compare_modes.py
python3 -m unittest discover -s tests -v
```

## Send traces to Sentry

```bash
python3 -m venv .venv
.venv/bin/pip install "sentry-sdk>=3,<4"
SENTRY_DSN="your dsn here" .venv/bin/python agent/compare_modes.py
```

Then open Sentry Dashboards, AI Agents, and look for the conversations `ledger-scout-naive-demo` and `ledger-scout-fixed-demo`.

## What the traces showed locally

| Mode | Model calls | Tool calls | Tool errors | Input tokens | Output tokens | Total tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Naive | 8 | 7 | 1 | 6941 | 486 | 7427 |
| Fixed | 6 | 5 | 0 | 1699 | 371 | 2070 |

The naive planner stuffed the full ledger into every model input, reloaded the ledger mid run, and asked for the `Food` category while the data uses `food`, so the strict tool rejected the call. The fixed planner sends a compact summary state and normalizes tool arguments. Same final answer, 5357 fewer tokens, a 72.1 percent drop. Cost is zero because the model runs locally. Token counts come from the local tokenizer in `count_tokens`.

## Evidence

1. `evidence/trace-naive.json` and `evidence/trace-fixed.json` hold the full local span trees.
2. `evidence/summary.json` holds the measured comparison.
3. `evidence/sentry-sdk-capture.json` holds a real sentry-sdk 3.1.0 envelope captured locally with a placeholder DSN and a capture transport. Nothing was sent to Sentry. It proves 12 spans serialize with the right `gen_ai` attributes.
4. `evidence/demo-local-transcript.txt` holds a real local terminal run of both modes, the comparison, and the unit tests.
5. `evidence/ledger-scout-demo.mp4` is an 82.6 second screen recording. It runs `python3 agent/compare_modes.py` live in a terminal, then walks through the real Sentry AI Agents overview, naive trace, broken tool span, and fixed trace from 20 December 2026.
