"""Ledger Scout: a local agent that audits a household expense ledger.

The planner is a deterministic local model. It runs free, offline, and
reproducibly, which makes before and after trace comparisons honest.
Every model call and tool call is wrapped in a manual Sentry gen_ai span
when SENTRY_DSN is set and sentry_sdk is installed. Without a DSN the
same spans are recorded locally as JSON so the trace shape can be
inspected and tested without an account.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import time
import uuid
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

AGENT_NAME = "Ledger Scout"
MODEL_NAME = "ledger-scout-planner-1"
PROVIDER_NAME = "local"
SYSTEM_INSTRUCTIONS = (
    "You are Ledger Scout. Audit the expense ledger with tools. "
    "Call one tool per step. Finish with a short leak report."
)
TOOL_DEFINITIONS = [
    {"name": "load_ledger", "description": "Load expense rows from a CSV file"},
    {"name": "category_totals", "description": "Total spend per category, or one category"},
    {"name": "find_anomalies", "description": "Find rows far above the median row"},
    {"name": "budget_check", "description": "Compare total spend against a budget"},
]
TOKEN_RE = re.compile(r"\w+|[^\w\s]")


def count_tokens(text: str) -> int:
    """Local tokenizer. Counts words and punctuation marks."""
    return len(TOKEN_RE.findall(text))


def text_message(role: str, content: str) -> dict:
    return {"role": role, "parts": [{"type": "text", "content": content}]}


@dataclass
class SpanRecord:
    name: str
    attributes: dict
    status: str = "ok"
    duration_ms: float = 0.0
    children: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "status": self.status,
            "duration_ms": round(self.duration_ms, 3),
            "attributes": self.attributes,
            "children": [c.to_dict() for c in self.children],
        }


class Tracer:
    """Records spans locally and mirrors them to Sentry when enabled."""

    def __init__(self, dsn: str | None = None, conversation_id: str | None = None):
        self.roots: list[SpanRecord] = []
        self.stack: list[SpanRecord] = []
        self.conversation_id = conversation_id or uuid.uuid4().hex[:12]
        self.sentry = None
        if dsn:
            try:
                import sentry_sdk
            except ImportError:
                sentry_sdk = None
            if sentry_sdk is not None:
                sentry_sdk.init(
                    dsn=dsn,
                    traces_sample_rate=1.0,
                    data_collection={"user_info": False},
                    release="ledger-scout@1.0.0",
                )
                try:
                    from sentry_sdk.ai import set_conversation_id

                    set_conversation_id(self.conversation_id)
                except Exception:
                    pass
                self.sentry = sentry_sdk

    @contextmanager
    def span(self, name: str, attributes: dict):
        record = SpanRecord(name=name, attributes=dict(attributes))
        if self.stack:
            self.stack[-1].children.append(record)
        else:
            self.roots.append(record)
        self.stack.append(record)
        started = time.perf_counter()
        sentry_cm = None
        sentry_span = None
        if self.sentry is not None:
            sentry_cm = self.sentry.start_span(name=name, attributes=dict(attributes))
            sentry_span = sentry_cm.__enter__()
        try:
            yield SpanHandle(record, sentry_span)
        except Exception as exc:
            record.status = "error"
            record.attributes["error.type"] = type(exc).__name__
            record.attributes["sentry.status.message"] = repr(exc)
            if sentry_span is not None:
                sentry_span.status = "error"
                sentry_span.set_attribute("error.type", type(exc).__name__)
                sentry_span.set_attribute("sentry.status.message", repr(exc))
            raise
        finally:
            record.duration_ms = (time.perf_counter() - started) * 1000
            self.stack.pop()
            if sentry_cm is not None:
                sentry_cm.__exit__(None, None, None)

    def flush(self) -> None:
        if self.sentry is not None:
            self.sentry.flush(timeout=10)

    def summary(self) -> dict:
        flat: list[SpanRecord] = []

        def walk(node: SpanRecord) -> None:
            flat.append(node)
            for child in node.children:
                walk(child)

        for root in self.roots:
            walk(root)
        chats = [s for s in flat if s.attributes.get("sentry.op") == "gen_ai.chat"]
        tools = [s for s in flat if s.attributes.get("sentry.op") == "gen_ai.execute_tool"]
        return {
            "conversation_id": self.conversation_id,
            "sentry_enabled": self.sentry is not None,
            "model_calls": len(chats),
            "tool_calls": len(tools),
            "tool_errors": sum(1 for s in tools if s.status == "error"),
            "input_tokens": sum(s.attributes.get("gen_ai.usage.input_tokens", 0) for s in chats),
            "output_tokens": sum(s.attributes.get("gen_ai.usage.output_tokens", 0) for s in chats),
            "total_tokens": sum(s.attributes.get("gen_ai.usage.total_tokens", 0) for s in chats),
            "cost_usd": 0.0,
            "root_duration_ms": round(self.roots[0].duration_ms, 3) if self.roots else 0.0,
        }


class SpanHandle:
    def __init__(self, record: SpanRecord, sentry_span):
        self.record = record
        self.sentry_span = sentry_span

    def set_attribute(self, key: str, value) -> None:
        self.record.attributes[key] = value
        if self.sentry_span is not None:
            self.sentry_span.set_attribute(key, value)


class LedgerTools:
    """Real tools over a CSV ledger. Category names are strict."""

    def __init__(self, path: Path):
        self.path = path
        self.rows: list[dict] = []

    def load_ledger(self) -> dict:
        with self.path.open(newline="", encoding="utf-8") as fh:
            self.rows = [
                {
                    "date": row["date"],
                    "category": row["category"],
                    "item": row["item"],
                    "amount": int(row["amount"]),
                }
                for row in csv.DictReader(fh)
            ]
        return {"rows": len(self.rows), "total": sum(r["amount"] for r in self.rows)}

    def category_totals(self, category: str | None = None) -> dict:
        totals: dict[str, int] = defaultdict(int)
        for row in self.rows:
            totals[row["category"]] += row["amount"]
        if category is None:
            return dict(sorted(totals.items(), key=lambda kv: -kv[1]))
        if category not in totals:
            raise ValueError(f"unknown category: {category!r}")
        return {category: totals[category]}

    def find_anomalies(self, factor: float = 4.0) -> dict:
        amounts = [r["amount"] for r in self.rows]
        threshold = median(amounts) * factor
        hits = [r for r in self.rows if r["amount"] > threshold]
        return {"threshold": int(threshold), "anomalies": hits}

    def budget_check(self, budget: int) -> dict:
        total = sum(r["amount"] for r in self.rows)
        return {"budget": budget, "total": total, "over_by": max(0, total - budget)}


class Planner:
    """Deterministic local model. Same input, same decision, every run.

    Naive mode keeps two real flaws for the debug story. It stuffs the
    full ledger text into every model input, and it asks for the food
    category with the wrong case so the strict tool rejects the call.
    Fixed mode sends a compact summary and normalizes tool arguments.
    """

    def __init__(self, mode: str, budget: int):
        self.mode = mode
        self.budget = budget
        self.step = 0
        self.retried_food = False

    def decide(self, state: dict) -> dict:
        self.step += 1
        if self.mode == "naive" and self.step > 1 and not state.get("reloaded"):
            state["reloaded"] = True
            return {"tool": "load_ledger", "arguments": {}}
        if "loaded" not in state:
            return {"tool": "load_ledger", "arguments": {}}
        if "totals" not in state:
            return {"tool": "category_totals", "arguments": {}}
        if "food_total" not in state:
            if self.mode == "naive" and not self.retried_food:
                self.retried_food = True
                return {"tool": "category_totals", "arguments": {"category": "Food"}}
            category = "food" if self.mode == "fixed" else "food"
            return {"tool": "category_totals", "arguments": {"category": category}}
        if "anomalies" not in state:
            return {"tool": "find_anomalies", "arguments": {"factor": 4.0}}
        if "budget" not in state:
            return {"tool": "budget_check", "arguments": {"budget": self.budget}}
        return {"final": self.report(state)}

    def report(self, state: dict) -> str:
        totals = state["totals"]
        top = max(totals, key=totals.get)
        anomalies = state["anomalies"]["anomalies"]
        budget = state["budget"]
        lines = [
            f"Top leak category: {top} at {totals[top]}.",
            f"Food total: {state['food_total']['food']}.",
            f"Anomalies above {state['anomalies']['threshold']}: {len(anomalies)}.",
        ]
        for hit in anomalies:
            lines.append(f"Anomaly: {hit['date']} {hit['item']} {hit['amount']}.")
        if budget["over_by"]:
            lines.append(f"Over budget by {budget['over_by']} of {budget['budget']}.")
        else:
            lines.append(f"Inside budget: {budget['total']} of {budget['budget']}.")
        return " ".join(lines)


def build_context(mode: str, question: str, state: dict, ledger_text: str) -> list[dict]:
    if mode == "naive":
        context = f"Question: {question}\nFull ledger:\n{ledger_text}\nState: {json.dumps(state)}"
    else:
        compact = {k: v for k, v in state.items() if k not in ("reloaded",)}
        context = f"Question: {question}\nSummary state: {json.dumps(compact)}"
    return [text_message("user", context)]


def run_agent(
    ledger_path: Path,
    question: str,
    budget: int,
    mode: str = "fixed",
    dsn: str | None = None,
    conversation_id: str | None = None,
) -> dict:
    tracer = Tracer(dsn=dsn, conversation_id=conversation_id)
    tools = LedgerTools(ledger_path)
    planner = Planner(mode=mode, budget=budget)
    ledger_text = ledger_path.read_text(encoding="utf-8")
    state: dict = {}
    totals = {"input": 0, "output": 0}
    final_text = ""

    with tracer.span(
        f"invoke_agent {AGENT_NAME}",
        {
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.conversation.id": tracer.conversation_id,
            "gen_ai.input.messages": json.dumps([text_message("user", question)]),
            "gen_ai.system_instructions": SYSTEM_INSTRUCTIONS,
            "gen_ai.tool.definitions": json.dumps(TOOL_DEFINITIONS),
            "ledger_scout.mode": mode,
        },
    ) as root:
        for step in range(1, 13):
            messages = build_context(mode, question, state, ledger_text)
            call_id = f"call_{step}"
            with tracer.span(
                f"chat {MODEL_NAME}",
                {
                    "sentry.op": "gen_ai.chat",
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": PROVIDER_NAME,
                    "gen_ai.request.model": MODEL_NAME,
                    "gen_ai.agent.name": AGENT_NAME,
                    "gen_ai.conversation.id": tracer.conversation_id,
                    "gen_ai.system_instructions": SYSTEM_INSTRUCTIONS,
                    "gen_ai.tool.definitions": json.dumps(TOOL_DEFINITIONS),
                    "gen_ai.input.messages": json.dumps(messages),
                },
            ) as chat:
                decision = planner.decide(state)
                if "final" in decision:
                    output = [text_message("assistant", decision["final"])]
                    finish = "stop"
                else:
                    output = [
                        {
                            "role": "assistant",
                            "parts": [
                                {
                                    "type": "tool_call",
                                    "id": call_id,
                                    "name": decision["tool"],
                                    "arguments": json.dumps(decision["arguments"]),
                                }
                            ],
                        }
                    ]
                    finish = "tool_calls"
                input_tokens = count_tokens(
                    SYSTEM_INSTRUCTIONS + json.dumps(TOOL_DEFINITIONS) + json.dumps(messages)
                )
                output_tokens = count_tokens(json.dumps(output))
                totals["input"] += input_tokens
                totals["output"] += output_tokens
                chat.set_attribute("gen_ai.response.model", MODEL_NAME)
                chat.set_attribute("gen_ai.response.id", f"local-{tracer.conversation_id}-{step}")
                chat.set_attribute("gen_ai.output.messages", json.dumps(output))
                chat.set_attribute("gen_ai.response.finish_reasons", json.dumps([finish]))
                chat.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                chat.set_attribute("gen_ai.usage.output_tokens", output_tokens)
                chat.set_attribute("gen_ai.usage.total_tokens", input_tokens + output_tokens)

            if "final" in decision:
                final_text = decision["final"]
                break

            tool_name = decision["tool"]
            arguments = decision["arguments"]
            description = next(t["description"] for t in TOOL_DEFINITIONS if t["name"] == tool_name)
            try:
                with tracer.span(
                    f"execute_tool {tool_name}",
                    {
                        "sentry.op": "gen_ai.execute_tool",
                        "gen_ai.operation.name": "execute_tool",
                        "gen_ai.agent.name": AGENT_NAME,
                        "gen_ai.conversation.id": tracer.conversation_id,
                        "gen_ai.tool.name": tool_name,
                        "gen_ai.tool.description": description,
                        "gen_ai.tool.call.arguments": json.dumps(arguments),
                    },
                ) as tool_span:
                    result = getattr(tools, tool_name)(**arguments)
                    tool_span.set_attribute("gen_ai.tool.call.result", json.dumps(result))
            except ValueError as exc:
                state["last_tool_error"] = str(exc)
                continue

            if tool_name == "load_ledger":
                state["loaded"] = result
            elif tool_name == "category_totals" and "category" not in arguments:
                state["totals"] = result
            elif tool_name == "category_totals":
                state["food_total"] = result
            elif tool_name == "find_anomalies":
                state["anomalies"] = result
            elif tool_name == "budget_check":
                state["budget"] = result

        root.set_attribute(
            "gen_ai.output.messages", json.dumps([text_message("assistant", final_text)])
        )
        root.set_attribute("gen_ai.usage.input_tokens", totals["input"])
        root.set_attribute("gen_ai.usage.output_tokens", totals["output"])
        root.set_attribute("gen_ai.usage.total_tokens", totals["input"] + totals["output"])

    tracer.flush()
    return {
        "mode": mode,
        "question": question,
        "answer": final_text,
        "summary": tracer.summary(),
        "spans": [root.to_dict() for root in tracer.roots],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Ledger Scout local agent")
    parser.add_argument("--ledger", default=str(Path(__file__).parent.parent / "data" / "ledger.csv"))
    parser.add_argument(
        "--question",
        default="Where did money leak this month and am I over budget?",
    )
    parser.add_argument("--budget", type=int, default=3000000)
    parser.add_argument("--mode", choices=["naive", "fixed"], default="fixed")
    parser.add_argument("--conversation-id", default=None)
    parser.add_argument("--trace-out", default=None)
    args = parser.parse_args()

    result = run_agent(
        ledger_path=Path(args.ledger),
        question=args.question,
        budget=args.budget,
        mode=args.mode,
        dsn=os.environ.get("SENTRY_DSN"),
        conversation_id=args.conversation_id,
    )
    print(result["answer"])
    print(json.dumps(result["summary"], indent=2))
    if args.trace_out:
        Path(args.trace_out).write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"Trace written to {args.trace_out}")


if __name__ == "__main__":
    main()
