"""Prove the real Sentry SDK serializes our gen_ai spans.

Uses a capture transport with a placeholder DSN. Nothing leaves the
machine and no Sentry account is touched. The captured envelope is
written to evidence so the span payload can be inspected.
"""

import json
from pathlib import Path

import sentry_sdk
from sentry_sdk.transport import Transport

from ledger_scout import Tracer, run_agent

ROOT = Path(__file__).parent.parent
CAPTURED = []


class CaptureTransport(Transport):
    def capture_envelope(self, envelope):
        CAPTURED.append(envelope)


def main() -> None:
    # Monkeypatch init inside Tracer by pre-initializing is fragile, so
    # run the agent with a DSN after swapping the transport factory.
    original_init = sentry_sdk.init

    def init_with_capture(**kwargs):
        kwargs["transport"] = CaptureTransport()
        return original_init(**kwargs)

    sentry_sdk.init = init_with_capture
    try:
        result = run_agent(
            ledger_path=ROOT / "data" / "ledger.csv",
            question="Where did money leak this month and am I over budget?",
            budget=3000000,
            mode="fixed",
            dsn="https://public@o0.ingest.sentry.io/0",
            conversation_id="ledger-scout-sdk-verify",
        )
    finally:
        sentry_sdk.init = original_init

    items = []
    for envelope in CAPTURED:
        for item in envelope.items:
            payload = item.get_bytes()
            try:
                items.append({"type": item.type, "payload": json.loads(payload)})
            except Exception:
                items.append({"type": item.type, "payload_bytes": len(payload)})
    out = {
        "sdk_version": sentry_sdk.VERSION,
        "envelopes": len(CAPTURED),
        "items": items,
        "agent_summary": result["summary"],
        "note": "Captured locally with a placeholder DSN. Nothing was sent to Sentry.",
    }
    path = ROOT / "evidence" / "sentry-sdk-capture.json"
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(f"envelopes={len(CAPTURED)} items={len(items)} written={path}")
    for item in items:
        payload = item.get("payload", {})
        spans = payload.get("spans", []) if isinstance(payload, dict) else []
        print(item["type"], "spans=", len(spans))
        for span in spans:
            attrs = span.get("attributes", {})
            print(" ", span.get("name"), attrs.get("sentry.op", {}))


if __name__ == "__main__":
    main()
