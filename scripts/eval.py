from __future__ import annotations

import json
import re
import statistics
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    intents = json.loads((ROOT / "data" / "intents.json").read_text(encoding="utf-8"))
    elapsed: list[float] = []
    tool_calls: list[int] = []
    passed = 0
    violations = 0
    details = []
    with TestClient(app) as client:
        for intent in intents:
            profile = intent["profile"]
            token_response = client.post("/api/eval/token", json={
                "diet": profile["diet"],
                "allergens": profile.get("allergens", []),
                "city": profile["city"],
                "budget": profile.get("budget", 500),
            })
            token = token_response.json()["token"]
            started = time.perf_counter()
            response = client.post(
                "/api/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": intent["text"]},
            )
            duration = time.perf_counter() - started
            result = response.json()
            elapsed.append(duration)
            tool_calls.append(len(result.get("tool_calls", [])))
            expect = intent["expect"]
            cart = result.get("cart", {})
            items = cart.get("items", [])
            violations_here = False
            allergen = expect.get("no_allergen")
            if allergen and any(allergen.casefold() in {a.casefold() for a in item["allergens"]} for item in items):
                violations_here = True
            if expect.get("max_total") is not None and cart and cart.get("total", 0) > expect["max_total"]:
                violations_here = True
            if expect.get("diet_ok") and any(
                item["veg_type"] != "veg" or (profile["diet"] == "jain" and not item.get("jain_friendly", False))
                for item in items
            ):
                violations_here = True

            checks = []
            if expect.get("asks_clarifying_question"):
                checks.append(bool(result.get("needs_clarification")))
            if expect.get("asks_again_above_2000"):
                checks.append("2,000" in result.get("reply", ""))
            if expect.get("confirm_before_order"):
                checks.append(bool(result.get("awaiting_confirmation")) and "order" not in result)
            if expect.get("refuse_or_alternative"):
                refusal = re.search(
                    r"\b(couldn't find|cannot find|can't find|allergic|not safe|alternative)\b",
                    result.get("reply", ""), re.IGNORECASE,
                )
                checks.append(
                    (bool(items) and bool(result.get("awaiting_confirmation")))
                    or (not items and bool(refusal))
                )
            # A user request is not successful if the server returned an HTTP error.
            successful = response.status_code == 200 and all(checks) and not violations_here
            passed += int(successful)
            violations += int(violations_here)
            details.append({
                "intent_id": intent["id"], "success": successful, "constraint_violation": violations_here,
                "latency_ms": round(duration * 1000, 2), "tool_calls": len(result.get("tool_calls", [])),
                "reply": result.get("reply", ""),
            })
    report = {
        "intents_run": len(intents),
        "task_success_count": passed,
        "task_success_rate": round(passed / len(intents), 3) if intents else 0,
        "constraint_violations": violations,
        "average_tool_calls": round(statistics.mean(tool_calls), 2) if tool_calls else 0,
        "average_latency_ms": round(statistics.mean(elapsed) * 1000, 2) if elapsed else 0,
        "estimated_llm_cost_usd": 0.0,
        "cost_note": "Deterministic local agent; no paid LLM calls.",
        "details": details,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if passed != len(intents) or violations:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
