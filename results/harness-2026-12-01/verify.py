"""Recompute the benchmark summaries from the accompanying CSV files."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import combinations
from pathlib import Path


HERE = Path(__file__).resolve().parent
STOCK = {"mantle", "langgraph"}
EXTRAS = {"agno", "crewai", "deepagents", "langchain", "livekit", "pipecat", "strands"}
ORIGINAL_REPORT = "original-report-2026-11-24"
NOVEMBER = "2026-11-25"
DECEMBER = tuple(f"2026-12-01-run-{n}" for n in (1, 2, 3))


def rows(name):
    with (HERE / name).open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def usd(n):
    return f"{n:.8f}"


def scenario_grid(records):
    slots = {(r["scenario"], r["ordinal"]) for r in records}
    scenarios = {scenario for scenario, _ in slots}
    require(len(records) == len(slots) == 93 and len(scenarios) == 31, "Expected 31 unique three-attempt scenarios")
    require(slots == {(s, str(n)) for s in scenarios for n in (1, 2, 3)}, "Unexpected original ordinal")
    return slots


def summarize_attempts():
    cohorts = defaultdict(list)
    for record in rows("attempts.csv"):
        cohorts[record["harness"], record["cohort"]].append(record)
    expected = {(h, c) for h in STOCK for c in (ORIGINAL_REPORT, NOVEMBER, *DECEMBER)}
    expected.update((h, DECEMBER[0]) for h in EXTRAS)
    require(set(cohorts) == expected, "Unexpected cohort list")

    summary = {}
    shared_slots = scenario_grid(cohorts["mantle", ORIGINAL_REPORT])
    for (harness, cohort), records in cohorts.items():
        require(scenario_grid(records) == shared_slots, f"Scenario inventory mismatch for {harness} {cohort}")
        results = Counter(r["outcome"] for r in records)
        require(set(results) <= {"pass", "scored_failure", "timeout", "unscored"}, "Unknown outcome")
        reliable = sum(n == 3 for n in Counter(r["scenario"] for r in records if r["outcome"] == "pass").values())
        spending = {}
        for role in ("agent", "simulator", "judge"):
            known = [Decimal(r[f"{role}_usd"]) for r in records if r[f"{role}_usd"]]
            require(all(x.is_finite() and x >= 0 for x in known), "Invalid recorded cost")
            spending[f"{role}_usd"] = usd(sum(known))
        supplemental = [
            Decimal(r["supplemental_native_agent_usd"]) for r in records if r["supplemental_native_agent_usd"]
        ]
        require(all(x.is_finite() and x >= 0 for x in supplemental), "Invalid supplemental cost")
        require(all(not (r["agent_usd"] and r["supplemental_native_agent_usd"]) for r in records), "Duplicate agent usage")
        agent = Decimal(spending["agent_usd"])
        summary.setdefault(harness, {})[cohort] = {
            "attempts": len(records), "passed": results["pass"], "scored_failure": results["scored_failure"],
            "timeout": results["timeout"], "unscored": results["unscored"], "all_three_passed": reliable,
            "agent_cost_rows_missing": sum(not r["agent_usd"] for r in records),
            **spending,
            "supplemental_native_agent_usd": usd(sum(supplemental)),
            "agent_usd_per_attempt": usd(agent / len(records)),
            "agent_usd_per_reliably_resolved_scenario": usd(agent / 3 / reliable),
        }
    totals = Counter()
    for group in summary.values():
        first = group[DECEMBER[0]]
        totals.update({key: first[key] for key in ("attempts", "passed", "scored_failure", "timeout", "unscored")})
    require(dict(totals) == {
        "attempts": 837, "passed": 640, "scored_failure": 162, "timeout": 35, "unscored": 0,
    }, "The nine-harness cohort totals differ from the reported experiment")
    return summary, dict(totals)


def summarize_averages(attempts):
    summaries = {}
    for harness in sorted(STOCK):
        summaries[harness] = {}
        for name, cohort_ids in (("all_five", (ORIGINAL_REPORT, NOVEMBER, *DECEMBER)), ("december_three", DECEMBER)):
            cohorts = [attempts[harness][key] for key in cohort_ids]
            count = len(cohorts)
            summaries[harness][name] = {
                "runs": count, "passed": sum(row["passed"] for row in cohorts),
                "attempts": sum(row["attempts"] for row in cohorts),
                "mean_scenarios_all_three_passed": str(sum(Decimal(row["all_three_passed"]) for row in cohorts) / count),
                "mean_agent_usd_per_run": usd(sum(Decimal(row["agent_usd"]) for row in cohorts) / count),
                "mean_agent_usd_per_attempt": usd(sum(Decimal(row["agent_usd"]) for row in cohorts) / count / 93),
                "mean_agent_usd_per_reliably_resolved_scenario": usd(sum(
                    Decimal(row["agent_usd"]) / 3 / row["all_three_passed"] for row in cohorts
                ) / count),
                "agent_cost_rows_missing": sum(row["agent_cost_rows_missing"] for row in cohorts),
            }
    return summaries


def summarize_regrades():
    cohorts = defaultdict(lambda: defaultdict(list))
    for row in rows("judge-regrades.csv"):
        cohorts[row["cohort"]][row["scenario"], row["ordinal"]].append(row)
    require(set(cohorts) == {ORIGINAL_REPORT, DECEMBER[0]}, "Unexpected judge replay cohorts")
    findings = {}
    for cohort, conversations in cohorts.items():
        scenario_grid([{"scenario": s, "ordinal": n} for s, n in conversations])
        round_passes = Counter()
        mixed_final, mixed_criteria, disagreements, changes = 0, 0, 0, 0
        cost = Decimal(0)
        for grades in conversations.values():
            require({r["regrade_round"] for r in grades} == set("12345") and len(grades) == 5, "Expected five regrades for each input")
            require(len({(r["original_pass"], r["assertions_pass"]) for r in grades}) == 1, "Original assertions changed across regrades")
            for r in grades:
                require(all(r[key] in {"0", "1"} for key in ("original_pass", "assertions_pass", "criteria_pass", "regrade_pass")), "Invalid verdict")
                require(int(r["regrade_pass"]) == (int(r["assertions_pass"]) and int(r["criteria_pass"])), "Grade changed the assertion contract")
                round_passes[int(r["regrade_round"])] += int(r["regrade_pass"])
                cost += Decimal(r["judge_usd"])
                changes += r["regrade_pass"] != r["original_pass"]
            mixed_final += len({r["regrade_pass"] for r in grades}) > 1
            mixed_criteria += len({r["criteria_pass"] for r in grades}) > 1
            disagreements += sum(a["criteria_pass"] != b["criteria_pass"] for a, b in combinations(grades, 2))
        findings[cohort] = {
            "passes_by_round": [round_passes[n] for n in range(1, 6)],
            "mixed_final_verdicts": mixed_final, "mixed_criteria_verdicts": mixed_criteria,
            "criteria_pair_disagreements": disagreements, "final_verdict_changes_from_original": changes,
            "judge_usd": usd(cost),
        }
    return findings


def summarize_behavior():
    cohorts = defaultdict(list)
    for row in rows("card-behavior.csv"):
        cohorts[row.pop("cohort")].append(row)
    require(set(cohorts) == {ORIGINAL_REPORT, NOVEMBER, DECEMBER[0]}, "Unexpected behavior cohorts")
    for records in cohorts.values():
        require(len(records) == len({r["scenario"] for r in records}) == 11, "Expected eleven distinct card scenarios")
    return {cohort: {
        k: sum(int(r[k]) for r in records) for k in records[0] if k != "scenario"
    } for cohort, records in cohorts.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print-summary", action="store_true", help="print the recomputed summary as JSON")
    args = parser.parse_args()
    attempts, totals = summarize_attempts()
    data = {
        "cohorts": attempts, "nine_harness_totals": totals,
        "stock_averages": summarize_averages(attempts),
        "judge_regrades": summarize_regrades(), "card_behavior": summarize_behavior(),
    }
    if args.print_summary:
        print(json.dumps(data, sort_keys=True, indent=2))
        return
    require(data == json.loads((HERE / "summary.json").read_text(encoding="utf-8")), "Summary differs from the retained per-attempt evidence")
    print("Verified 1,581 benchmark slots, 930 judge regrades and 33 card-behavior rows.")


if __name__ == "__main__":
    main()
