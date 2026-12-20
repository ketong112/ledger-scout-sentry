# Demo Script

Target length under two minutes. Record a real screen capture. Do not fake the Sentry dashboard.

## Scene 1. The question. 0 to 15 seconds

Show the ledger file and say: "Ledger Scout audits a household expense ledger. One question. Where did money leak this month, and am I over budget? The planner is a deterministic local model, so the run is free and reproducible."

## Scene 2. Naive run. 15 to 45 seconds

Run `python3 agent/ledger_scout.py --mode naive`. Show the answer and the summary. Say: "Eight model calls, seven tool calls, one tool error, 7427 tokens. The trace shows why. The full ledger rides inside every model input, the ledger reloads mid run, and one tool call asks for Food with a capital F while the data says food. The strict tool rejects it."

## Scene 3. Sentry trace. 45 to 75 seconds

Open the real Sentry dashboard from the approved account. Show Dashboards, AI Agents, then the naive conversation. Click the error tool span. Say: "Here is the broken execute_tool span with error status, and here are the chat spans carrying the token usage."

This scene needs the real DSN run first. Until then, show `evidence/trace-naive.json` and label it local evidence on screen.

## Scene 4. Fixed run. 75 to 105 seconds

Run `python3 agent/ledger_scout.py --mode fixed`. Say: "The fix sends a compact summary state instead of the full ledger, loads once, and normalizes tool arguments. Six model calls, five tool calls, zero errors, 2070 tokens. Same answer, 72.1 percent fewer tokens, zero cost because the model is local."

## Scene 5. Close. 105 to 120 seconds

Show both summaries side by side. Say: "The traces turned a vague feeling of waste into three exact fixes. That is the whole point of tracing an agent."
