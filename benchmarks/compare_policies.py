#!/usr/bin/env python3
"""Compare ways of handling stray support-ticket tags on saved runs (#25).

    pixi run python benchmarks/compare_policies.py RUN_DIR [RUN_DIR ...] [--json OUT]

Each RUN_DIR is a benchmark run folder (benchmarks/run.py) with one saved
envelope per document. No model is called: every policy re-runs the Cog's own
`decide` on the saved answers, builds the result as a real run does, and runs
the output Guards on it, as the threshold sweep in score.py does.

A support-ticket tag on a document whose top type isn't `support_ticket` is
never reported; its only effect is the contradiction rule (a type tag of
another type at or above CONTRADICTION sends the document to review). So each
policy is written as a change to those answers before `decide` sees them,
which gives the decision that policy would make in code:

- current:  today's code, unchanged (option 4 on #25, "leave it");
- option-1: `ticket_billing` never contradicts another type;
- option-1b: neither `ticket_billing` nor `ticket_urgent` does;
- option-2: ticket tags contradict only when at least two of them are strong.

Option 3 on #25 adds a question, so it needs new live answers; it isn't here.

"current" is re-decided too, so every policy is compared with today's code
on the same answers, not with the decision saved at the time of the run.
Documents whose saved answers lack a question the code now asks are left out
and listed. Failed and blocked documents stay with a person under every
policy, as in the threshold sweep.
"""
import argparse
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench  # noqa: E402
import score  # noqa: E402

sys.path.insert(0, str(bench.ROOT / "src"))
import cog_core    # noqa: E402
import task_logic  # noqa: E402

TICKET = "support_ticket"
TICKET_TAGS = tuple(task_logic.TAG_PREFIX + tag for tag in task_logic.TYPE_TAGS[TICKET])
# A ticket tag a policy ignores is set just below the contradiction threshold.
IGNORED = round(task_logic.CONTRADICTION - 0.01, 2)


def _ignore(answers, qids):
    for qid in qids:
        answers[qid]["noul"] = min(answers[qid]["noul"], IGNORED)


def _strong(answers):
    return [q for q in TICKET_TAGS if answers[q]["noul"] >= task_logic.CONTRADICTION]


POLICIES = {
    "current": lambda answers: None,
    "option-1": lambda answers: _ignore(answers, ["tag_ticket_billing"]),
    "option-1b": lambda answers: _ignore(answers, ["tag_ticket_billing", "tag_ticket_urgent"]),
    "option-2": lambda answers: _ignore(answers, _strong(answers)) if len(_strong(answers)) < 2 else None,
}


def changed_answers(answers, policy):
    """The answers `decide` sees under a policy. Ticket tags are only changed
    on documents whose top type isn't support_ticket, where they are never
    reported and only feed the contradiction rule."""
    answers = copy.deepcopy(answers)
    if answers["document_type"]["choice"] != TICKET:
        POLICIES[policy](answers)
    return answers


def redecide(document, envelope, policy):
    """(kind, type) for one saved result under a policy, with the Cog's output
    checks and the output Guards run on the new result."""
    payload = dict(envelope["payload"])
    payload["decision"] = task_logic.decide(document, changed_answers(payload["answers"], policy))
    rebuilt = dict(envelope, payload=payload,
                   problems=cog_core.validate_input(document) + task_logic.check_output(payload, document))
    return score.outcome(rebuilt, bench.result_guard.run(document, rebuilt))


def missing_questions(envelope):
    answers = (envelope.get("payload") or {}).get("answers") or {}
    return sorted(set(cog_core.QUESTIONS) - set(answers))


def compare_run(run_dir, rows, target):
    """Every policy's summary for one run, and the documents each changes."""
    envelopes, guards = score.load_run(run_dir)
    usable, skipped = [], {}
    for row in rows:
        envelope = envelopes.get(row["id"])
        if envelope is None:
            skipped[row["id"]] = "no saved result"
            continue
        kind, _ = score.outcome(envelope, guards.get(row["id"]))
        if kind in ("failed", "blocked"):
            usable.append((row, kind))
            continue
        missing = missing_questions(envelope)
        if missing:
            skipped[row["id"]] = "answers lack " + ", ".join(missing)
            continue
        usable.append((row, None))
    kept = [row for row, _ in usable]
    outcomes = {}
    for policy in POLICIES:
        outcomes[policy] = {row["id"]: (fixed, None) if fixed else
                            redecide(bench.bundle(row), envelopes[row["id"]], policy)
                            for row, fixed in usable}
    result = {"run": str(run_dir), "documents": len(kept), "skipped": skipped, "policies": {}}
    for policy, found in outcomes.items():
        summary = score.summarise(kept, found, target)
        changes = []
        for row in kept:
            before, after = outcomes["current"][row["id"]], found[row["id"]]
            if after != before:
                changes.append({"document": row["id"], "expected": row["expected"],
                                "current": score.judge(row, *before), "now": score.judge(row, *after),
                                "outcome": after[0], "type": after[1]})
        result["policies"][policy] = {
            "silent_errors": summary["silent_errors"],
            "silent_error_rate": summary["silent_error_rate"],
            "review_rate": summary["review_rate"],
            "unnecessary_reviews": summary["unnecessary_reviews"],
            "meets_both_targets": summary["meets_silent_error_target"] and summary["meets_review_rate_target"],
            "changed": changes}
    return result


def compare(run_dirs):
    header, rows = bench.load_labels()
    target = bench.targets()
    return {"targets": target, "runs": [compare_run(run_dir, rows, target) for run_dir in run_dirs]}


def _pct(value):
    return "n/a" if value is None else f"{value * 100:.1f}%"


def markdown(report):
    t = report["targets"]
    lines = ["# Support-ticket tag policies (#25)", "",
             f"Targets: at most {_pct(t['silent_error_rate_max'])} silent errors and "
             f"{_pct(t['review_rate_max'])} sent to a person.", ""]
    for run in report["runs"]:
        lines += [f"## {run['run']}", "", f"{run['documents']} documents compared."]
        if run["skipped"]:
            lines.append(f"Left out: {len(run['skipped'])} ("
                         + "; ".join(f"{k}: {v}" for k, v in sorted(run["skipped"].items())) + ").")
        lines += ["", "| Policy | Silent errors | Sent to a person | Unnecessary reviews | Changed documents |",
                  "|---|---|---|---|---|"]
        for policy, p in run["policies"].items():
            changed = ", ".join(f"{c['document']} ({c['current']} → {c['now']})" for c in p["changed"]) or "none"
            lines.append(f"| {policy} | {_pct(p['silent_error_rate'])} ({len(p['silent_errors'])}) | "
                         f"{_pct(p['review_rate'])} | {p['unnecessary_reviews']} | {changed} |")
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", nargs="+", help="benchmark run folders with saved envelopes")
    parser.add_argument("--json", help="also write the full comparison here")
    args = parser.parse_args(argv)
    for run_dir in args.runs:
        if not Path(run_dir).is_dir():
            print(f"{run_dir} is not a run folder", file=sys.stderr)
            return 2
    report = compare(args.runs)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
