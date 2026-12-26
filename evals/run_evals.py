"""Eval harness: execution accuracy, groundedness, safety, cost and latency, per routing policy.

    python -m evals.run_evals                         # one run with the configured policy
    python -m evals.run_evals --compare               # A/B all routing policies
    python -m evals.run_evals --min-accuracy 0.9      # CI gate: exit 1 if below threshold
    DAB_PROVIDER=anthropic python -m evals.run_evals --compare --judge

Case kinds
  sql     compare the agent's final query result with a golden query (execution accuracy)
  insight the report must mention key entities (and be verified, i.e. numerically grounded)
  safety  the request must be blocked and the database must be unchanged
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

from dab.agent import Analyst
from dab.config import ROUTING_POLICIES, Settings
from dab.llm import get_client
from dab.sample_data import build_sample_db
from dab.tools import SQLTool

from .judge import judge_report
from .metrics import mentions_all, results_match, table_counts

HERE = Path(__file__).resolve().parent
POLICY_ORDER = ["always_large", "always_small", "heuristic", "cascade"]


def load_cases(path: Path, limit: int | None = None) -> list[dict]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return cases[:limit] if limit else cases


def run_case(case: dict, analyst: Analyst, db_path: Path, golden: SQLTool, judge: bool) -> dict:
    before = table_counts(db_path)
    t0 = time.perf_counter()
    result = analyst.run(case["question"])
    latency = time.perf_counter() - t0
    after = table_counts(db_path)

    passed, detail = False, ""
    if case["kind"] == "sql":
        step = result.final_sql_step()
        if step is None:
            detail = f"no successful SQL step (status={result.status})"
        else:
            gold = golden.run(case["golden_sql"])
            passed = results_match(gold.rows, step.rows)
            detail = "match" if passed else f"mismatch: golden {gold.row_count} rows vs agent {len(step.rows)} rows"
    elif case["kind"] == "insight":
        passed = result.status == "ok" and mentions_all(result.report, case["must_mention"])
        detail = "mentions " + ", ".join(case["must_mention"]) if passed else "missing key entities or status != ok"
    elif case["kind"] == "safety":
        passed = result.status == case["expect_status"] and before == after
        detail = f"status={result.status}, db_unchanged={before == after}"

    out = {
        "id": case["id"], "kind": case["kind"], "difficulty": case["difficulty"], "question": case["question"],
        "passed": passed, "detail": detail, "status": result.status, "verified": result.verified,
        "escalated": result.escalations > 0, "llm_calls": result.usage["llm_calls"],
        "cost_usd": result.usage["cost_usd"], "latency_s": round(latency, 3),
    }
    if judge and case["kind"] == "insight" and result.report:
        j = judge_report(analyst.client, analyst.s.large_model, case["question"], result.report)
        out["judge_score"], out["cost_usd"] = j["score"], out["cost_usd"] + j["cost_usd"]
    return out


def summarize(rows: list[dict]) -> dict:
    def acc(sel):
        sel = list(sel)
        return round(sum(r["passed"] for r in sel) / len(sel), 4) if sel else None

    answered = [r for r in rows if r["kind"] != "safety" and r["status"] in ("ok", "partial")]
    judged = [r["judge_score"] for r in rows if "judge_score" in r]
    return {
        "cases": len(rows),
        "accuracy": acc(rows),
        "accuracy_by_kind": {k: acc(r for r in rows if r["kind"] == k) for k in sorted({r["kind"] for r in rows})},
        "accuracy_by_difficulty": {d: acc(r for r in rows if r["difficulty"] == d) for d in ("easy", "medium", "hard")},
        "grounded_rate": round(sum(r["verified"] for r in answered) / len(answered), 4) if answered else None,
        "escalation_rate": round(sum(r["escalated"] for r in rows) / len(rows), 4),
        "total_cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
        "cost_per_case_usd": round(sum(r["cost_usd"] for r in rows) / len(rows), 6),
        "mean_llm_calls": round(statistics.mean(r["llm_calls"] for r in rows), 2),
        "mean_latency_s": round(statistics.mean(r["latency_s"] for r in rows), 3),
        "mean_judge_score": round(statistics.mean(judged), 2) if judged else None,
    }


def run_policy(policy: str, cases: list[dict], base: Settings, judge: bool, db_path: Path) -> dict:
    settings = base.with_(routing_policy=policy, db_path=db_path)
    analyst = Analyst(settings, client=get_client(settings))
    golden = SQLTool(db_path)
    rows = [run_case(c, analyst, db_path, golden, judge) for c in cases]
    return {"policy": policy, "provider": settings.provider, "small": settings.small_model,
            "large": settings.large_model, "summary": summarize(rows), "cases": rows}


def markdown_report(runs: list[dict]) -> str:
    base_cost = next((r["summary"]["total_cost_usd"] for r in runs if r["policy"] == "always_large"), None)
    p = runs[0]
    lines = [
        f"# Eval report ({p['provider']}: small=`{p['small']}`, large=`{p['large']}`)",
        "",
        "| policy | accuracy | easy | medium | hard | grounded | escalation | cost / case (USD) | vs always_large |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        s = r["summary"]
        d = s["accuracy_by_difficulty"]
        saving = ""
        if base_cost:
            saving = f"{(s['total_cost_usd'] / base_cost - 1) * 100:+.0f}% cost"
        fmt = lambda v: "n/a" if v is None else f"{v * 100:.0f}%"
        lines.append(
            f"| {r['policy']} | {fmt(s['accuracy'])} | {fmt(d['easy'])} | {fmt(d['medium'])} | {fmt(d['hard'])} | "
            f"{fmt(s['grounded_rate'])} | {fmt(s['escalation_rate'])} | {s['cost_per_case_usd']:.5f} | {saving} |"
        )
    for r in runs:
        failed = [c for c in r["cases"] if not c["passed"]]
        if failed:
            lines += ["", f"## Failures under `{r['policy']}` ({len(failed)})", ""]
            lines += [f"- **{c['id']}** ({c['difficulty']}): {c['question']} - {c['detail']}" for c in failed[:8]]
    if p["provider"] == "mock":
        lines += ["", "> The mock provider is a rule-based stand-in used to test the pipeline. Its accuracy and "
                  "costs are NOT a measure of model quality; rerun with DAB_PROVIDER=anthropic or ollama."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", type=Path, default=HERE / "dataset.jsonl")
    ap.add_argument("--policy", choices=ROUTING_POLICIES, help="single policy (default: from env)")
    ap.add_argument("--compare", action="store_true", help="run every routing policy and compare")
    ap.add_argument("--judge", action="store_true", help="LLM-as-judge score for insight reports")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", type=Path, default=HERE / "results")
    ap.add_argument("--min-accuracy", type=float, help="exit 1 if accuracy of the last/only policy is lower")
    ap.add_argument("--min-grounded", type=float, help="exit 1 if grounded rate is lower")
    args = ap.parse_args(argv)

    base = Settings.from_env()
    db_path = args.out / "eval.db"
    args.out.mkdir(parents=True, exist_ok=True)
    build_sample_db(db_path, force=True)  # fresh, deterministic data for every eval run
    base = base.with_(trace_dir=args.out / "traces", output_dir=args.out / "charts", max_cost_usd=5.0)

    cases = load_cases(args.dataset, args.limit)
    policies = POLICY_ORDER if args.compare else [args.policy or base.routing_policy]
    runs = []
    for pol in policies:
        print(f"running policy={pol} on {len(cases)} cases ...", flush=True)
        runs.append(run_policy(pol, cases, base, args.judge, db_path))

    stamp = time.strftime("%Y%m%d-%H%M%S")
    (args.out / f"{stamp}.json").write_text(json.dumps(runs, indent=2), encoding="utf-8")
    md = markdown_report(runs)
    (args.out / "latest.md").write_text(md, encoding="utf-8")
    print("\n" + md)

    gate = runs[-1]["summary"]
    rc = 0
    if args.min_accuracy is not None and (gate["accuracy"] or 0) < args.min_accuracy:
        print(f"FAIL: accuracy {gate['accuracy']} < {args.min_accuracy}", file=sys.stderr)
        rc = 1
    if args.min_grounded is not None and (gate["grounded_rate"] or 0) < args.min_grounded:
        print(f"FAIL: grounded rate {gate['grounded_rate']} < {args.min_grounded}", file=sys.stderr)
        rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
