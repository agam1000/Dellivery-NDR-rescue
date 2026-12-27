from pathlib import Path
from app.eval.run_eval import evaluate_dataset


def test_evaluation_runs_on_sample_conversations():
    dataset = Path(__file__).resolve().parents[3] / "sample_conversations.jsonl"
    assert dataset.exists()
    report = evaluate_dataset(dataset)
    assert report["total_cases"] == 300
    m = report["metrics"]
    assert m["reason_classification_accuracy"] == 1.0
    assert m["policy_violation_rate"] == 0.0
    assert m["duplicate_operation_rate"] == 0.0
    assert m["intent_extraction_accuracy"] >= 0.7
    assert m["resolution_decision_accuracy"] >= 0.7
