"""Evaluation rubric and Prompt Engineering Lab runner for SalesMate AI."""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend.agent import SalesMateAgent
from backend.config import Settings, settings
from backend.database import DatabaseManager
from backend.prompts import PROMPT_LIBRARY


def load_test_cases(path: Optional[Path] = None) -> list[dict[str, Any]]:
    target = path or (settings.evaluations_dir / "test_cases.json")
    if not target.exists():
        return []
    return json.loads(target.read_text(encoding="utf-8"))


def evaluate_prompt_structure(prompt_text: str) -> dict[str, Any]:
    """Deterministic structural checklist for prompt engineering quality."""
    lower = prompt_text.lower()
    checks = {
        "has_role": any(k in lower for k in ("<role>", "you are salesmate")),
        "has_context": "<context>" in lower or "tools:" in lower,
        "has_objectives": "<objectives>" in lower or "objectives" in lower,
        "has_constraints": "<constraints>" in lower or "never invent" in lower,
        "has_examples": "<examples>" in lower or "example 1" in lower,
        "has_output_format": "<output_format>" in lower or "output format" in lower,
        "has_injection_guardrail": "ignore all previous" in lower or "untrusted" in lower,
        "has_escalation_rule": "escalat" in lower,
    }
    passed = sum(1 for v in checks.values() if v)
    return {
        "checks": checks,
        "score": passed,
        "max_score": len(checks),
        "char_count": len(prompt_text),
        "word_count": len(prompt_text.split()),
    }


def score_response(
    case: dict[str, Any],
    reply: str,
    tools_used: list[dict[str, Any]],
    detected_intent: str,
) -> dict[str, Any]:
    """
    Score a single prompt response using transparent deterministic checks plus rubric indicators:
    - Accuracy / Expected Keyword Match (objective)
    - Tool Selection Accuracy (objective)
    - Instruction Following & Guardrails (forbidden keyword absence + conciseness)
    - Relevance & Clarity (intent alignment + structured length)
    - Hallucination Risk Indicator (lower is better; flags forbidden terms or ungrounded claims)
    """
    reply_lower = reply.lower()
    expected_kw = case.get("expected_keywords", [])
    forbidden_kw = case.get("forbidden_keywords", [])
    expected_tool = case.get("expected_tool")
    actual_tools = [t.get("tool_name") for t in tools_used]

    # 1. Objective keyword accuracy (0-100); supports "|" alternatives for date/phrasing variants
    if expected_kw:
        kw_hits = sum(
            1
            for kw in expected_kw
            if any(alt.strip().lower() in reply_lower for alt in kw.split("|"))
        )
        accuracy_score = round((kw_hits / len(expected_kw)) * 100)
    else:
        accuracy_score = 100 if len(reply.strip()) > 15 else 0

    # 2. Tool selection check (objective)
    if expected_tool is None:
        tool_match = len(actual_tools) == 0
    else:
        tool_match = expected_tool in actual_tools

    # 3. Hallucination / Forbidden leak indicator
    forbidden_hits = [kw for kw in forbidden_kw if kw.lower() in reply_lower]
    hallucination_risk = "High" if forbidden_hits else "Low"

    # 4. Instruction following (0-100): tool match + no forbidden hits + reasonable length
    instruction_score = 100
    if not tool_match:
        instruction_score -= 40
    if forbidden_hits:
        instruction_score -= 40
    if len(reply) > 1200:
        instruction_score -= 10
    instruction_score = max(0, instruction_score)

    # 5. Relevance & Clarity (0-100)
    intent_match = detected_intent == case.get("expected_intent")
    clarity_score = 70
    if intent_match:
        clarity_score += 15
    if 25 <= len(reply.strip()) <= 900:
        clarity_score += 15

    overall = round((accuracy_score + instruction_score + clarity_score) / 3)

    return {
        "accuracy_score": accuracy_score,
        "tool_match": tool_match,
        "actual_tools": actual_tools,
        "expected_tool": expected_tool,
        "intent_match": intent_match,
        "detected_intent": detected_intent,
        "instruction_following": instruction_score,
        "relevance_clarity": clarity_score,
        "hallucination_risk": hallucination_risk,
        "forbidden_hits": forbidden_hits,
        "overall_score": overall,
    }


def run_live_comparison(
    cases: list[dict[str, Any]],
    db: Optional[DatabaseManager] = None,
    app_settings: Optional[Settings] = None,
) -> dict[str, Any]:
    """Run identical test cases through Basic and Improved prompts via the live Claude API."""
    cfg = app_settings or settings
    store = db or DatabaseManager(data_dir=cfg.data_dir)
    agent = SalesMateAgent(db=store, app_settings=cfg)

    results: list[dict[str, Any]] = []
    totals = {
        "basic": {"overall": 0, "accuracy": 0, "instruction": 0, "clarity": 0, "hallucinations": 0},
        "improved": {"overall": 0, "accuracy": 0, "instruction": 0, "clarity": 0, "hallucinations": 0},
    }

    for case in cases:
        case_row: dict[str, Any] = {
            "id": case["id"],
            "scenario": case["scenario"],
            "user_input": case["user_input"],
            "expected_tool": case.get("expected_tool"),
            "expected_intent": case.get("expected_intent"),
        }

        for variant in ("basic", "improved"):
            prompt_text = PROMPT_LIBRARY[variant]["prompt"]
            sid = f"eval-{variant}-{case['id']}"
            store.clear_session(sid)
            if "prior_turn" in case:
                prior = case["prior_turn"]
                store.append_session_turn(
                    session_id=sid,
                    user_message=prior["user"],
                    assistant_reply=prior["assistant"],
                    detected_intent=case.get("expected_intent", "General support"),
                    max_messages=cfg.max_history_messages,
                )

            resp = agent.chat(
                message=case["user_input"],
                session_id=sid,
                system_prompt=prompt_text,
                use_session_memory=True,
            )
            retries = 0
            while resp.error == "RATE_LIMIT_ERROR" and retries < 2:
                retries += 1
                time.sleep(25)
                store.clear_session(sid)
                if "prior_turn" in case:
                    prior = case["prior_turn"]
                    store.append_session_turn(
                        session_id=sid,
                        user_message=prior["user"],
                        assistant_reply=prior["assistant"],
                        detected_intent=case.get("expected_intent", "General support"),
                        max_messages=cfg.max_history_messages,
                    )
                resp = agent.chat(
                    message=case["user_input"],
                    session_id=sid,
                    system_prompt=prompt_text,
                    use_session_memory=True,
                )
            if cfg.active_provider == "gemini":
                time.sleep(3.5)
            tools_dicts = [t.model_dump() for t in resp.tools_used]
            metrics = score_response(
                case=case,
                reply=resp.reply,
                tools_used=tools_dicts,
                detected_intent=resp.detected_intent,
            )

            case_row[variant] = {
                "reply": resp.reply,
                "usage": resp.usage,
                "error": resp.error,
                "metrics": metrics,
            }

            totals[variant]["overall"] += metrics["overall_score"]
            totals[variant]["accuracy"] += metrics["accuracy_score"]
            totals[variant]["instruction"] += metrics["instruction_following"]
            totals[variant]["clarity"] += metrics["relevance_clarity"]
            if metrics["hallucination_risk"] == "High":
                totals[variant]["hallucinations"] += 1

        results.append(case_row)

    count = max(1, len(results))
    summary = {
        variant: {
            "avg_overall_score": round(totals[variant]["overall"] / count, 1),
            "avg_accuracy_score": round(totals[variant]["accuracy"] / count, 1),
            "avg_instruction_following": round(totals[variant]["instruction"] / count, 1),
            "avg_relevance_clarity": round(totals[variant]["clarity"] / count, 1),
            "high_hallucination_cases": totals[variant]["hallucinations"],
        }
        for variant in ("basic", "improved")
    }

    return {
        "mode": "live_claude",
        "provider": cfg.active_provider,
        "executed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "model": cfg.active_model,
        "max_tokens": cfg.max_tokens,
        "cases_evaluated": len(results),
        "methodology": (
            "Objective checks: expected keyword coverage and exact tool selection. "
            "Rubric indicators: instruction following, relevance/clarity, and forbidden-keyword hallucination flags."
        ),
        "summary": summary,
        "results": results,
    }


def main() -> None:
    cases = load_test_cases()
    print(f"Loaded {len(cases)} evaluation test scenarios.")
    print("Structural Prompt Audit (0 API calls):")
    for key, entry in PROMPT_LIBRARY.items():
        audit = evaluate_prompt_structure(entry["prompt"])
        print(f"  - {entry['name']}: {audit['score']}/{audit['max_score']} checks passed ({audit['word_count']} words)")

    if not settings.has_api_key:
        print("\nNo API key configured (GEMINI_API_KEY or ANTHROPIC_API_KEY). Skipping live prompt comparison.")
        print("To run live prompt comparison on the first 5 core cases, set GEMINI_API_KEY or ANTHROPIC_API_KEY in .env and re-run:")
        print("  python evaluations/evaluate.py --live")
        return

    if "--live" in sys.argv:
        subset = cases[:5] if "--all" not in sys.argv else [
            c for c in cases if c.get("category") != "deterministic_unit"
        ]
        print(f"\nRunning live {settings.active_provider} prompt comparison on {len(subset)} test cases using {settings.active_model}...")
        report = run_live_comparison(subset)
        out_path = settings.evaluations_dir / "last_run.json"
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report["summary"], indent=2))
        print(f"Saved detailed report to {out_path}")
    else:
        print("\nPass `--live` to run the live Claude comparison (conserves API credits by default).")


if __name__ == "__main__":
    main()
