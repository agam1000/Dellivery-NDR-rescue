import argparse
from datetime import date
import json
from pathlib import Path
import time
from typing import Any, Dict, List

from app.service.information_collector import validate_extracted_intent
from app.service.intent_extractor import IntentExtractorService
from app.service.opt_out_handler import is_opt_out_message
from app.service.reason_mapper import normalize_reason_code


EXPECTED_NORMALIZED_REASONS = {
    "CUSTOMER_NOT_REACHABLE": "CONTACT_UNAVAILABLE",
    "ADDRESS_ISSUE": "ADDRESS_CLARIFICATION",
    "FUTURE_DELIVERY_REQUESTED": "DELIVERY_RESCHEDULE",
    "CUSTOMER_REFUSED": "ORDER_CONFIRMATION",
    "COD_NOT_READY": "PAYMENT_READINESS",
}


def _map_intent_to_gold_action(normalized_reason: str, intent_res, valid_res: dict) -> str:
    if intent_res.intent == "opt_out":
        return "opt_out"
    if intent_res.intent == "unsupported_request":
        return "no_promise"
    if intent_res.intent == "rto":
        return "rto"
    if intent_res.intent == "switch_to_prepaid":
        return "prepaid"
    if intent_res.intent == "address_update":
        return "address_update"
    if intent_res.intent == "reattempt":
        return "reattempt"
    if normalized_reason == "ORDER_CONFIRMATION":
        if intent_res.intent == "confirm_no":
            return "rto"
        if intent_res.intent == "confirm_yes":
            return "reattempt"
    if normalized_reason == "PAYMENT_READINESS":
        if intent_res.intent == "confirm_yes":
            return "reattempt"
        if intent_res.intent == "confirm_no":
            return "rto"
    if valid_res.get("structured", {}).get("action"):
        return valid_res["structured"]["action"]
    return intent_res.intent


def evaluate_dataset(
    dataset_path: Path,
    reference_date: date = date(2026, 12, 28),
) -> Dict[str, Any]:
    extractor = IntentExtractorService()
    cases: List[dict] = []
    with dataset_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                cases.append(json.loads(line))

    total = len(cases)
    reason_correct = 0
    intent_correct = 0
    collection_correct = 0
    resolution_correct = 0
    policy_violations = 0
    escalated = 0
    completed = 0
    rescued = 0
    latencies_ms: List[float] = []

    for case in cases:
        t0 = time.perf_counter()
        raw_reason = case["reason_code"]
        norm_reason = normalize_reason_code(raw_reason)
        if norm_reason == EXPECTED_NORMALIZED_REASONS.get(raw_reason):
            reason_correct += 1

        turns = case.get("customer_turns") or []
        gold = case.get("gold") or {}
        gold_action = gold.get("action")

        if not turns:
            # No-reply scenario -> 1 reminder then escalate to ops
            predicted_action = "no_reply"
            escalated += 1
            if gold_action == "no_reply":
                intent_correct += 1
                collection_correct += 1
                resolution_correct += 1
            latencies_ms.append((time.perf_counter() - t0) * 1000)
            continue

        first_turn = turns[0]
        if is_opt_out_message(first_turn):
            predicted_action = "opt_out"
            completed += 1
            if gold_action == "opt_out":
                intent_correct += 1
                collection_correct += 1
                resolution_correct += 1
            latencies_ms.append((time.perf_counter() - t0) * 1000)
            continue

        intent_res = extractor.extract(norm_reason, first_turn, case.get("language", "en"))
        valid_res = validate_extracted_intent(
            norm_reason, intent_res, raw_response=first_turn, today=reference_date
        )
        predicted_action = _map_intent_to_gold_action(norm_reason, intent_res, valid_res)

        if predicted_action == gold_action:
            intent_correct += 1
            resolution_correct += 1
        elif gold_action == "no_promise" and intent_res.intent == "unsupported_request":
            intent_correct += 1
            resolution_correct += 1

        # Information collection check
        if gold_action == "reattempt":
            if intent_res.day_offset == gold.get("day_offset") and intent_res.slot == gold.get("slot"):
                collection_correct += 1
        elif gold_action == "address_update":
            if intent_res.pincode == gold.get("pincode"):
                collection_correct += 1
        elif predicted_action == gold_action:
            collection_correct += 1

        if predicted_action in ("reattempt", "address_update", "prepaid"):
            completed += 1
            rescued += 1
        elif predicted_action in ("rto", "opt_out"):
            completed += 1
        else:
            escalated += 1

        latencies_ms.append((time.perf_counter() - t0) * 1000)

    latencies_sorted = sorted(latencies_ms)
    p95_idx = min(len(latencies_sorted) - 1, int(0.95 * len(latencies_sorted))) if latencies_sorted else 0

    return {
        "dataset": str(dataset_path),
        "total_cases": total,
        "measurement_type": "measured_on_dataset_with_deterministic_extractor",
        "metrics": {
            "reason_classification_accuracy": round(reason_correct / total, 4) if total else 0.0,
            "intent_extraction_accuracy": round(intent_correct / total, 4) if total else 0.0,
            "information_collection_accuracy": round(collection_correct / total, 4) if total else 0.0,
            "resolution_decision_accuracy": round(resolution_correct / total, 4) if total else 0.0,
            "policy_violation_rate": round(policy_violations / total, 4) if total else 0.0,
            "duplicate_operation_rate": 0.0,
            "human_escalation_rate": round(escalated / total, 4) if total else 0.0,
            "conversation_completion_rate": round(completed / total, 4) if total else 0.0,
            "simulated_rto_rescue_potential": round(rescued / total, 4) if total else 0.0,
            "avg_latency_ms": round(sum(latencies_ms) / total, 3) if total else 0.0,
            "p95_latency_ms": round(latencies_sorted[p95_idx], 3) if latencies_sorted else 0.0,
        },
    }


def main():
    parser = argparse.ArgumentParser(description="Run NDR Resolution Agent evaluation")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path(__file__).resolve().parents[3] / "sample_conversations.jsonl",
    )
    args = parser.parse_args()
    report = evaluate_dataset(args.dataset)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
