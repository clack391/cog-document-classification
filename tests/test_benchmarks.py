"""The benchmark set and its tooling, model-free.

The scoring is tested with answers built from the labels ("oracle" answers),
then with deliberately wrong answers, and against hand-calculated numbers. No
model is called; live runs use the same code paths with real answers.
"""
import copy
import io
import json
import shutil
import sys
import tempfile
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for folder in ("src", "guards", "benchmarks"):
    sys.path.insert(0, str(ROOT / folder))

import bench          # noqa: E402
import cog_core       # noqa: E402
import repo_guard     # noqa: E402
import run as bench_run    # noqa: E402
import score          # noqa: E402

VOCAB = bench.vocabulary()
HEADER, ROWS = bench.load_labels()
TYPES = VOCAB["types"]


def quietly(function, *args):
    """Run a command-line entry point without printing its report."""
    with redirect_stdout(io.StringIO()):
        return function(*args)


def oracle_result(row, top=None, probability=None):
    """A System One result that agrees with the labels. A document labeled for
    review gets an unsure answer. `top` and `probability` override the answer
    to the type question."""
    if top is None:
        top = row["expected"] if row["expected"] != bench.REVIEW else (row["alternatives"] or ["other"])[0]
    if probability is None:
        probability = 0.9 if row["expected"] != bench.REVIEW else 0.4
    rest = round((1 - probability) / (len(TYPES) - 1), 6)
    answers = {}
    for qid, question in cog_core.QUESTIONS.items():
        if qid == "issuer":
            issuer = "bank_or_card_issuer" if top == "bank_statement" else "anyone_else"
            answers[qid] = {"type": "choice", "choice": issuer, "confidence": 0.94,
                            "probabilities": {o: (0.95 if o == issuer else 0.01) for o in question["criteria"]}}
        elif question["type"] == "choice":
            confidence = round((probability - 1 / len(TYPES)) / (1 - 1 / len(TYPES)), 2)
            answers[qid] = {"type": "choice", "choice": top, "confidence": confidence,
                            "probabilities": {t: (probability if t == top else rest) for t in TYPES}}
        elif qid == "text_legible":
            answers[qid] = {"type": "noul", "noul": 0.1 if row["frame_rule"] == "garbled-text" else 0.95}
        elif qid == "main_document_clear":
            answers[qid] = {"type": "noul", "noul": 0.1 if row["frame_rule"] == "no-main-document" else 0.95}
        else:
            answers[qid] = {"type": "noul", "noul": 0.9 if qid[len("tag_"):] in row["tags"] else 0.05}
    return {"model": "oracle", "answer_source": "system-one-model", "answers": answers,
            "usage": {"input_tokens": None, "output_tokens": None}}


class Workspace(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_with(self, results, name="run"):
        answers = self.tmp / f"answers-{name}"
        answers.mkdir()
        for row in ROWS:
            (answers / f"{row['id']}.json").write_text(json.dumps(results[row["id"]]), encoding="utf-8")
        out = self.tmp / name
        bench_run.run(ROWS, bench_run.replay_invoker(answers), out, "replay", name)
        return out


class TheSet(unittest.TestCase):
    def test_the_labels_are_valid_and_cover_every_frame_rule(self):
        self.assertEqual(bench.validate(HEADER, ROWS, VOCAB), [])

    def test_every_document_is_accepted_by_the_cogs_input_contract(self):
        for row in ROWS:
            with self.subTest(document=row["id"]):
                prepared = cog_core.prepare(bench.bundle(row))
                self.assertEqual(prepared["task"]["state"], {"text": bench.document_text(row)})

    def test_both_splits_have_documents_and_review_cases(self):
        for split in bench.SPLITS:
            rows = [r for r in ROWS if r["split"] == split]
            self.assertGreater(len(rows), 0)
        self.assertGreaterEqual(sum(r["expected"] == bench.REVIEW for r in ROWS), 3)

    def test_the_targets_are_the_agreed_values(self):
        target = bench.targets()
        self.assertEqual((target["silent_error_rate_max"], target["review_rate_max"]), (0.02, 0.15))

    def test_the_benchmark_documents_hold_no_real_identifiers(self):
        files = [f"benchmarks/{r['file']}" for r in ROWS]
        self.assertEqual(repo_guard.scan(ROOT, files), [])


class Validation(unittest.TestCase):
    def test_labels_saved_by_excel_still_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            bom = Path(tmp) / "labels.csv"
            bom.write_bytes(b"\xef\xbb\xbf" + bench.LABELS.read_bytes())
            header, rows = bench.load_labels(bom)
        self.assertEqual(bench.validate(header, rows, VOCAB), [])

    def test_semicolon_separated_labels_get_a_clear_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            semi = Path(tmp) / "labels.csv"
            semi.write_text(";".join(bench.COLUMNS) + "\n", encoding="utf-8")
            header, rows = bench.load_labels(semi)
        self.assertTrue(any("semicolons" in p for p in bench.validate(header, rows, VOCAB)))

    def test_a_document_that_is_not_utf8_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "documents").mkdir()
            (Path(tmp) / "documents" / "cp1252.txt").write_bytes("caf\u00e9 receipt".encode("cp1252"))
            rows = copy.deepcopy(ROWS)
            rows[0]["file"] = "documents/cp1252.txt"
            problems = bench.validate(HEADER, rows, VOCAB, root=Path(tmp))
        self.assertTrue(any("not UTF-8" in p for p in problems if "line 2 " in p), problems[:3])

    def test_public_documents_live_in_external_and_synthetic_ones_do_not(self):
        cases = {
            "synthetic file in external/": (dict(file="external/x.txt"), "public ones in external/"),
            "public file in documents/": (dict(source="public:CC-BY-4.0"), "public ones in external/"),
            "public file not downloaded": (dict(file="external/missing.txt", source="public:CC-BY-4.0"),
                                           "downloaded first"),
        }
        for name, (change, expected) in cases.items():
            with self.subTest(case=name):
                rows = copy.deepcopy(ROWS)
                rows[0].update(change)
                self.assertTrue(any(expected in p for p in bench.validate(HEADER, rows, VOCAB)), name)

    def test_required_rules_stay_in_step_with_the_frame(self):
        frame = bench.result_guard.FRAME.read_text(encoding="utf-8")
        self.assertEqual(sorted(bench.RULE_PHRASES), sorted(bench.REQUIRED_RULES))
        for rule, phrase in {**bench.RULE_PHRASES, **{p: p for p in bench.EXEMPT_RULE_PHRASES}}.items():
            with self.subTest(rule=rule):
                self.assertIn(phrase, frame, "the Frame no longer contains this rule's wording")
        rules = frame.split("## Rules", 1)[1].split("\n## ", 1)[0]
        heading, unmatched = None, []
        for line in rules.splitlines():
            if line and not line.startswith(("-", " ")) and line.rstrip().endswith(":"):
                heading = line
            elif line.startswith("- ") and heading and not heading.startswith(bench.NON_DOCUMENT_SECTIONS):
                phrases = list(bench.RULE_PHRASES.values()) + list(bench.EXEMPT_RULE_PHRASES)
                if not any(p in line for p in phrases):
                    unmatched.append(line)
        self.assertEqual(unmatched, [], "Frame rules with no benchmark rule: add them to REQUIRED_RULES")

    def broken(self, **change):
        rows = copy.deepcopy(ROWS)
        rows[0].update(change)
        return bench.validate(HEADER, rows, VOCAB)

    def test_bad_labels_are_reported(self):
        cases = {
            "tag": dict(tags=["not_a_tag"]),
            "type tag of another type": dict(tags=["contains_financial_amounts", "ticket_urgent"]),
            "invoice without amounts": dict(tags=["time_sensitive"]),
            "unknown type": dict(expected="receipt"),
            "missing file": dict(file="documents/does-not-exist.txt"),
            "file outside documents": dict(file="labels.csv"),
            "split": dict(split="train"),
            "source": dict(source="internet"),
            "reserved id": dict(id="report-1"),
            "rule": dict(frame_rule="made-up-rule"),
            "tag both expected and optional": dict(optional_tags=["time_sensitive"]),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                self.assertTrue(self.broken(**change), f"{name} was not caught")

    def test_duplicate_ids_and_missing_rules_are_reported(self):
        rows = copy.deepcopy(ROWS)
        rows[1]["id"] = rows[0]["id"]
        self.assertTrue(any("duplicate" in p for p in bench.validate(HEADER, rows, VOCAB)))
        rows = [r for r in copy.deepcopy(ROWS) if r["frame_rule"] != "payslip"]
        self.assertTrue(any("payslip" in p for p in bench.validate(HEADER, rows, VOCAB)))

    def test_a_tag_no_document_expects_is_reported(self):
        rows = copy.deepcopy(ROWS)
        for row in rows:
            if "contract_amendment" in row["tags"]:
                row["tags"].remove("contract_amendment")
        self.assertTrue(any("'contract_amendment' is expected in 0" in p for p in bench.validate(HEADER, rows, VOCAB)))

    def test_wrong_columns_are_reported(self):
        self.assertTrue(bench.validate(HEADER[:-1], ROWS, VOCAB))


class Scoring(Workspace):
    def test_perfect_answers_score_perfectly(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        report = score.score(out)
        overall = report["overall"]
        reviews = sum(r["expected"] == bench.REVIEW for r in ROWS)
        self.assertEqual(overall["documents"], len(ROWS))
        self.assertEqual(overall["silent_errors"], [])
        self.assertEqual((overall["review"], overall["blocked"], overall["failed"]), (reviews, 0, 0))
        self.assertEqual(overall["unnecessary_reviews"], 0)
        self.assertEqual(overall["accuracy_when_classified"], 1.0)
        self.assertAlmostEqual(overall["review_rate"], reviews / len(ROWS))
        self.assertTrue(overall["meets_silent_error_target"] and overall["meets_review_rate_target"])
        self.assertEqual((report["tags"]["overall"]["precision"], report["tags"]["overall"]["recall"]), (1.0, 1.0))
        self.assertEqual(report["threshold_sweep"]["recommended"], 0.85)
        run_summary = json.loads((out / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((run_summary["failed"], run_summary["guard_failures"]), ([], []))

    def test_confident_wrong_answers_are_silent_errors(self):
        results = {r["id"]: oracle_result(r) for r in ROWS}
        results["inv-standard"] = oracle_result(next(r for r in ROWS if r["id"] == "inv-standard"), top="other")
        unclear = next(r for r in ROWS if r["id"] == "unclear-invoice-or-statement")
        results[unclear["id"]] = oracle_result(unclear, top="other", probability=0.95)
        overall = score.score(self.run_with(results))["overall"]
        self.assertEqual(sorted(overall["silent_errors"]), ["inv-standard", "unclear-invoice-or-statement"])
        self.assertAlmostEqual(overall["silent_error_rate"], 2 / len(ROWS))
        self.assertFalse(overall["meets_silent_error_target"])

    def test_too_little_text_goes_to_review_even_when_answered_confidently(self):
        results = {r["id"]: oracle_result(r) for r in ROWS}
        short = next(r for r in ROWS if r["id"] == "unclear-attachment-note")
        results[short["id"]] = oracle_result(short, top="other", probability=0.95)
        report = score.score(self.run_with(results))
        self.assertEqual(report["overall"]["silent_errors"], [])
        self.assertEqual(report["by_document"][short["id"]]["judged"], "correct")

    def test_unsure_wrong_answers_go_to_review_instead(self):
        results = {r["id"]: oracle_result(r) for r in ROWS}
        results["inv-standard"] = oracle_result(next(r for r in ROWS if r["id"] == "inv-standard"),
                                                top="other", probability=0.5)
        report = score.score(self.run_with(results))
        self.assertEqual(report["overall"]["silent_errors"], [])
        self.assertEqual(report["by_document"]["inv-standard"]["judged"], "unnecessary_review")

    def test_the_sweep_finds_the_threshold_that_removes_silent_errors(self):
        # Enough wrong answers to break the silent error target at any set
        # size: one more than 2% of the documents. Each states amounts, or the
        # invoice-without-amounts rule would send it to review instead.
        target = bench.targets()["silent_error_rate_max"]
        count = int(target * len(ROWS)) + 1
        wrong = [r for r in ROWS if r["expected"] == "other" and "invoice" not in r["alternatives"]
                 and "contains_financial_amounts" in r["tags"]][:count]
        self.assertEqual(len(wrong), count, "not enough `other` documents with amounts to plant")
        results = {r["id"]: oracle_result(r) for r in ROWS}
        for row in wrong:
            results[row["id"]] = oracle_result(row, top="invoice", probability=0.75)   # confidence 0.70
        report = score.score(self.run_with(results))
        self.assertEqual(report["overall"]["silent_errors"], [])                # 0.70 < 0.85 already
        points = {p["threshold"]: p for p in report["threshold_sweep"]["points"]}
        self.assertEqual(points[0.6]["silent_errors"], count)
        self.assertGreater(points[0.6]["silent_error_rate"], target)
        self.assertEqual(points[0.75]["silent_errors"], 0)
        rates = [p["review_rate"] for p in report["threshold_sweep"]["points"]]
        self.assertEqual(rates, sorted(rates), "review rate must not fall as the threshold rises")
        self.assertEqual(report["threshold_sweep"]["recommended"], 0.85)

    def test_alternatives_are_accepted(self):
        row = dict(next(r for r in ROWS if r["id"] == "quote"), alternatives=["invoice"])
        self.assertEqual(score.judge(row, "classified", "invoice"), "correct")
        review_row = dict(next(r for r in ROWS if r["expected"] == bench.REVIEW), alternatives=["other"])
        self.assertEqual(score.judge(review_row, "classified", "other"), "correct")
        self.assertEqual(score.judge(review_row, "classified", "invoice"), "silent_error")

    def test_failed_and_blocked_results_go_to_a_person_and_are_never_silent(self):
        results = {r["id"]: oracle_result(r) for r in ROWS}

        def invoke(row, document):
            if row["id"] == "receipt":
                raise RuntimeError("provider unavailable")
            envelope = bench_run.replay_invoker(answers)(row, document)
            if row["id"] == "payslip":
                envelope["payload"]["decision"]["tags"].append("not_a_tag")   # the known-vocabulary Guard fails
            return envelope
        answers = self.tmp / "answers"
        answers.mkdir()
        for row in ROWS:
            (answers / f"{row['id']}.json").write_text(json.dumps(results[row["id"]]), encoding="utf-8")
        out = self.tmp / "run"
        summary = bench_run.run(ROWS, invoke, out, "replay", "run")
        self.assertEqual((summary["failed"], summary["guard_failures"]), (["receipt"], ["payslip"]))
        overall = score.score(out)["overall"]
        self.assertEqual((overall["failed"], overall["blocked"], overall["silent_errors"]), (1, 1, []))

    def test_a_split_scores_only_its_documents(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        test_rows = [r for r in ROWS if r["split"] == "test"]
        self.assertEqual(score.score(out, "test")["overall"]["documents"], len(test_rows))

    def test_calibration_with_known_answers(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        cal = score.score(out)["calibration"]
        typed = sum(r["expected"] != bench.REVIEW for r in ROWS)
        busy = [b for b in cal["bins"] if b["documents"]]
        self.assertEqual(len(busy), 1)
        self.assertEqual((busy[0]["from"], busy[0]["documents"], busy[0]["accuracy"]), (0.8, typed, 1.0))
        self.assertAlmostEqual(cal["expected_calibration_error"], 0.1)    # always right at probability 0.9

    def test_the_report_is_written_and_readable(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        self.assertEqual(quietly(score.main, [str(out)]), 0)
        text = (out / "report.md").read_text(encoding="utf-8")
        self.assertIn("Silent error rate", text)
        self.assertIn("Recommended on this split: **0.85**", text)
        self.assertEqual(json.loads((out / "report.json").read_text(encoding="utf-8"))["overall"]["documents"], len(ROWS))
        self.assertEqual(quietly(score.main, [str(out), "--split", "tune"]), 0)
        self.assertTrue((out / "report-tune.md").exists())
        self.assertEqual(score.score(out)["overall"]["documents"], len(ROWS), "reports must not be read as results")


    def test_the_sweep_runs_the_guards_on_newly_classified_results(self):
        results = {r["id"]: oracle_result(r) for r in ROWS}
        quote = next(r for r in ROWS if r["id"] == "quote")
        results["quote"] = oracle_result(quote, top="invoice", probability=0.75)   # confidence 0.70
        out = self.run_with(results)                     # in review at 0.85, classified below 0.70
        real_run = bench.result_guard.run

        def blocks_classified_quotes(document, envelope, frame_text=None):
            report = real_run(document, envelope, frame_text)
            if document["document_id"] == "quote" and envelope["payload"]["decision"]["status"] == "classified":
                report = dict(report, status="fail")
            return report
        with mock.patch.object(bench.result_guard, "run", blocks_classified_quotes):
            points = {p["threshold"]: p for p in score.score(out)["threshold_sweep"]["points"]}
        self.assertEqual(points[0.6]["silent_errors"], 0, "a result the Guards block is never a silent error")
        self.assertEqual(points[0.6]["review_rate"], points[0.85]["review_rate"])


class Robustness(Workspace):
    def test_missing_guard_reports_are_recomputed_instead_of_crashing(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        for guard in out.glob("*.guard.json"):
            guard.unlink()
        envelope = json.loads((out / "payslip.json").read_text(encoding="utf-8"))
        envelope["payload"]["decision"]["tags"].append("not_a_tag")
        (out / "payslip.json").write_text(json.dumps(envelope), encoding="utf-8")
        report = score.score(out)
        self.assertEqual(report["by_document"]["payslip"]["outcome"], "blocked")
        self.assertTrue(any("were run now" in w for w in report["warnings"]))

    def test_changes_since_the_run_are_reported(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        self.assertEqual(score.score(out)["warnings"], [])
        edited = self.tmp / "labels.csv"
        edited.write_text(bench.LABELS.read_text(encoding="utf-8").replace("Payslip", "Payslip, edited"),
                          encoding="utf-8")
        self.assertTrue(any("labels changed" in w for w in score.score(out, labels_path=edited)["warnings"]))
        recorded = json.loads((out / "run.json").read_text(encoding="utf-8"))
        recorded["fingerprints"]["task_logic"] = "0" * 64
        (out / "run.json").write_text(json.dumps(recorded), encoding="utf-8")
        report = score.score(out)
        self.assertTrue(any("decision code changed" in w for w in report["warnings"]))
        self.assertIn("**Warning:**", score.markdown(report))
        recorded["fingerprints"]["guards"] = "0" * 64
        (out / "run.json").write_text(json.dumps(recorded), encoding="utf-8")
        self.assertTrue(any("Guards changed" in w for w in score.score(out)["warnings"]))
        (out / "run.json").unlink()
        self.assertTrue(any("no fingerprints" in w for w in score.score(out)["warnings"]))

    def test_fingerprints_ignore_line_endings(self):
        crlf = self.tmp / "labels.csv"
        crlf.write_bytes(bench.LABELS.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(bench.fingerprints(crlf), bench.fingerprints())
        self.assertEqual(set(bench.fingerprints()), {"labels", "task_logic", "extraction", "frame", "guards"})


class Statistics(unittest.TestCase):
    def test_calibration_bin_edges(self):
        row = next(r for r in ROWS if r["id"] == "inv-standard")
        expectations = {0.0: 0.0, 0.49: 0.0, 0.5: 0.5, 0.89: 0.8, 0.9: 0.9, 1.0: 0.9}
        for confidence, low_edge in expectations.items():
            with self.subTest(confidence=confidence):
                result = oracle_result(row)
                result["answers"]["document_type"]["confidence"] = confidence
                envelope = {"payload": {"answers": result["answers"]}}
                bins = score.calibration([row], {row["id"]: envelope})["bins"]
                busy = [b for b in bins if b["documents"]]
                self.assertEqual(len(busy), 1)
                self.assertEqual(busy[0]["from"], low_edge)

    def test_wilson_upper_bound(self):
        self.assertAlmostEqual(score.wilson_upper(0, 30), 3.8416 / 33.8416, places=4)
        self.assertAlmostEqual(score.wilson_upper(1, 10), 0.4042, places=3)
        self.assertIsNone(score.wilson_upper(0, 0))

    def test_outcomes(self):
        ok = {"ok": True, "payload": {"decision": {"status": "classified", "document_type": "invoice"}}}
        self.assertEqual(score.outcome(ok, {"status": "pass"}), ("classified", "invoice"))
        self.assertEqual(score.outcome(ok, {"status": "warn"}), ("classified", "invoice"))
        self.assertEqual(score.outcome(ok, {"status": "fail"}), ("blocked", None))
        self.assertEqual(score.outcome({"ok": False, "payload": None}, None), ("failed", None))

    def test_the_sweep_restores_the_real_threshold(self):
        before = score.task_logic.MIN_TYPE_CONFIDENCE
        with score.threshold(0.5):
            self.assertEqual(score.task_logic.MIN_TYPE_CONFIDENCE, 0.5)
        self.assertEqual(score.task_logic.MIN_TYPE_CONFIDENCE, before)


class Runner(Workspace):
    def test_a_run_never_overwrites_an_earlier_one(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        with self.assertRaises(FileExistsError):
            bench_run.run(ROWS, lambda row, doc: {}, out, "replay", "again")

    def test_the_command_line_end_to_end(self):
        answers = self.tmp / "answers"
        answers.mkdir()
        for row in ROWS:
            (answers / f"{row['id']}.json").write_text(json.dumps(oracle_result(row)), encoding="utf-8")
        args = ["replay", "--answers", str(answers), "--name", "cli", "--results", str(self.tmp)]
        self.assertEqual(quietly(bench_run.main, args), 0)
        self.assertEqual(quietly(bench_run.main, args), 2, "an existing run name is refused")
        self.assertEqual(len(list((self.tmp / "cli").glob("*.guard.json"))), len(ROWS))

    def test_saved_envelopes_can_be_replayed(self):
        first = self.run_with({r["id"]: oracle_result(r) for r in ROWS}, "first")
        answers = self.tmp / "from-envelopes"
        answers.mkdir()
        for row in ROWS:
            shutil.copy(first / f"{row['id']}.json", answers / f"{row['id']}.json")
        second = self.tmp / "second"
        bench_run.run(ROWS, bench_run.replay_invoker(answers), second, "replay", "second")
        self.assertEqual(score.score(first)["overall"], score.score(second)["overall"])

    def test_live_mode_never_calls_a_model_in_tests(self):
        """live_invoke is tested with a fake subprocess, so the test suite stays
        model-free even after a provider has been activated."""
        row = ROWS[0]
        document = bench.bundle(row)
        good = cog_core.finish(document, oracle_result(row), {"kind": "fake-live"})
        cases = {
            "success": (subprocess.CompletedProcess([], 0, json.dumps(good), ""), None),
            "error from ask-composed": (subprocess.CompletedProcess([], 1, json.dumps({"error": "not activated"}), ""),
                                        "not activated"),
            "no JSON": (subprocess.CompletedProcess([], 1, "Traceback ...", "boom"), "no JSON"),
            "timeout": (subprocess.TimeoutExpired(["ask-composed"], bench_run.LIVE_TIMEOUT_S), None),
        }
        for name, (outcome, message) in cases.items():
            with self.subTest(case=name), mock.patch.object(bench_run.subprocess, "run") as fake:
                if isinstance(outcome, Exception):
                    fake.side_effect = outcome
                    with self.assertRaises(subprocess.TimeoutExpired):
                        bench_run.live_invoke(row, document)
                    continue
                fake.return_value = outcome
                if message is None:
                    self.assertEqual(bench_run.live_invoke(row, document)["payload"], good["payload"])
                else:
                    with self.assertRaisesRegex(RuntimeError, message):
                        bench_run.live_invoke(row, document)
                command = fake.call_args.args[0]
                self.assertTrue(str(command[1]).endswith("composed_usage.py"))

    def test_a_timeout_becomes_a_failed_document_not_a_crash(self):
        with mock.patch.object(bench_run.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired(["ask-composed"], 1)):
            summary = bench_run.run(ROWS[:2], bench_run.live_invoke, self.tmp / "timeouts", "live", "timeouts")
        self.assertEqual(summary["failed"], [ROWS[0]["id"], ROWS[1]["id"]])
        envelope = json.loads((self.tmp / "timeouts" / f"{ROWS[0]['id']}.json").read_text(encoding="utf-8"))
        self.assertEqual((envelope["envelope"], envelope["cog"], envelope["ok"], envelope["error"]["code"]),
                         (1, cog_core.SELF_ID, False, "invocation-failed"))

    def test_a_run_records_what_it_was_built_from(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        recorded = json.loads((out / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(recorded["cog"], cog_core.SELF_ID)
        self.assertEqual(recorded["fingerprints"], bench.fingerprints())


if __name__ == "__main__":
    unittest.main()


import compare_policies  # noqa: E402


class TicketTagPolicies(Workspace):
    """#25: each policy on saved answers, with stray ticket tags planted."""

    def answers(self, doc_id, top=None, probability=None, **tags):
        row = next(r for r in ROWS if r["id"] == doc_id)
        result = oracle_result(row, top=top, probability=probability)
        for tag, value in tags.items():
            result["answers"]["tag_" + tag]["noul"] = value
        return result

    def compare(self, planted):
        results = {r["id"]: oracle_result(r) for r in ROWS}
        results.update(planted)
        report = compare_policies.compare([self.run_with(results)])
        return report["runs"][0]

    def judged(self, run, policy, doc_id):
        changed = {c["document"]: c["now"] for c in run["policies"][policy]["changed"]}
        return changed.get(doc_id, "unchanged")

    def test_a_stray_billing_tag_on_a_clear_statement(self):
        run = self.compare({"card-statement": self.answers("card-statement", ticket_billing=0.95)})
        self.assertEqual(run["policies"]["current"]["unnecessary_reviews"], 1)
        for policy in ("option-1", "option-1b", "option-2"):
            with self.subTest(policy=policy):
                self.assertEqual(self.judged(run, policy, "card-statement"), "correct")
                self.assertEqual(run["policies"][policy]["unnecessary_reviews"], 0)

    def test_a_stray_urgent_tag_is_ignored_only_by_option_1b_and_2(self):
        run = self.compare({"incident-report": self.answers("incident-report", ticket_urgent=0.95)})
        self.assertEqual(self.judged(run, "option-1", "incident-report"), "unchanged")
        self.assertEqual(self.judged(run, "option-1b", "incident-report"), "correct")
        self.assertEqual(self.judged(run, "option-2", "incident-report"), "correct")

    def test_a_catch_lost_shows_as_a_silent_error(self):
        wrong = self.answers("unclear-invoice-or-statement", top="bank_statement", probability=0.95,
                             ticket_billing=0.95)
        run = self.compare({"unclear-invoice-or-statement": wrong})
        self.assertEqual(run["policies"]["current"]["silent_errors"], [])
        self.assertEqual(run["policies"]["option-1"]["silent_errors"], ["unclear-invoice-or-statement"])
        change = run["policies"]["option-1"]["changed"][0]
        self.assertEqual((change["current"], change["now"], change["type"]), ("correct", "silent_error", "bank_statement"))

    def test_option_2_keeps_two_strong_ticket_tags_as_a_contradiction(self):
        wrong = self.answers("unclear-invoice-or-statement", top="bank_statement", probability=0.95,
                             ticket_billing=0.95, ticket_urgent=0.95)
        run = self.compare({"unclear-invoice-or-statement": wrong})
        self.assertEqual(run["policies"]["option-2"]["silent_errors"], [])
        self.assertEqual(run["policies"]["option-1"]["silent_errors"], [])
        self.assertEqual(run["policies"]["option-1b"]["silent_errors"], ["unclear-invoice-or-statement"])

    def test_ticket_tags_on_a_ticket_are_never_changed(self):
        ticket = next(r for r in ROWS if r["expected"] == "support_ticket")
        answers = self.answers(ticket["id"])["answers"]
        answers["tag_ticket_billing"]["noul"] = 0.95
        for policy in compare_policies.POLICIES:
            with self.subTest(policy=policy):
                self.assertEqual(compare_policies.changed_answers(answers, policy), answers)

    def test_with_oracle_answers_no_policy_changes_anything(self):
        run = self.compare({})
        for policy, found in run["policies"].items():
            with self.subTest(policy=policy):
                self.assertEqual(found["changed"], [])
                self.assertEqual(found["silent_errors"], [])

    def test_answers_from_older_questions_are_left_out_and_listed(self):
        results = {r["id"]: oracle_result(r) for r in ROWS}
        out = self.run_with(results)
        saved = out / "card-statement.json"
        envelope = json.loads(saved.read_text(encoding="utf-8"))
        del envelope["payload"]["answers"]["issuer"]
        saved.write_text(json.dumps(envelope), encoding="utf-8")
        run = compare_policies.compare([out])["runs"][0]
        self.assertEqual(run["skipped"], {"card-statement": "answers lack issuer"})
        self.assertEqual(run["documents"], len(ROWS) - 1)

    def older_run(self, qid):
        """An oracle run whose saved answers predate `qid`."""
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        for saved in out.glob("*.json"):
            envelope = json.loads(saved.read_text(encoding="utf-8"))
            answers = (envelope.get("payload") or {}).get("answers")
            if answers and qid in answers:
                del answers[qid]
                saved.write_text(json.dumps(envelope), encoding="utf-8")
        return out

    def test_a_question_the_run_predates_can_be_filled(self):
        out = self.older_run("main_document_clear")
        left_out = compare_policies.compare([out])["runs"][0]
        self.assertEqual(left_out["documents"], 0)
        run = compare_policies.compare([out], {"main_document_clear": 1.0})["runs"][0]
        self.assertEqual(run["skipped"], {})
        self.assertEqual(run["documents"], len(ROWS))
        self.assertEqual(len(run["filled"]["main_document_clear"]), len(ROWS))
        # The saved answers said no-main-document had no clear main document,
        # so filling 1.0 changes its decision, and the run says so.
        self.assertEqual(run["not_reproduced"], ["no-main-document"])

    def test_a_fill_covers_only_the_question_it_names(self):
        out = self.older_run("issuer")
        run = compare_policies.compare([out], {"main_document_clear": 1.0})["runs"][0]
        self.assertEqual(run["documents"], 0)
        self.assertEqual(run["filled"], {"main_document_clear": []})

    def test_a_fill_never_replaces_an_answer_the_run_has(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        run = compare_policies.compare([out], {"main_document_clear": 1.0})["runs"][0]
        self.assertEqual(run["filled"], {"main_document_clear": []})
        self.assertEqual(run["not_reproduced"], [])

    def test_a_saved_decision_todays_code_does_not_reach_is_listed(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        saved = out / "card-statement.json"
        envelope = json.loads(saved.read_text(encoding="utf-8"))
        envelope["payload"]["decision"]["document_type"] = "invoice"
        saved.write_text(json.dumps(envelope), encoding="utf-8")
        run = compare_policies.compare([out])["runs"][0]
        self.assertEqual(run["not_reproduced"], ["card-statement"])

    def test_reproduced_ignores_reason_wording_and_fields_added_since(self):
        saved = {"status": "classified", "document_type": "invoice", "reasons": ["the text has 17 words"]}
        today = dict(saved, reasons=["the text has 18 words"], file={"format": "text"})
        self.assertTrue(compare_policies.reproduces(today, saved))
        self.assertFalse(compare_policies.reproduces(dict(today, status="needs_review"), saved))

    def test_fill_takes_a_yes_no_question_and_a_score(self):
        self.assertEqual(compare_policies.parse_fill("main_document_clear=0.8"), ("main_document_clear", 0.8))
        for bad in ("main_document_clear", "document_type=1.0", "no_such_question=1.0",
                    "main_document_clear=1.5", "main_document_clear=yes", "main_document_clear=nan"):
            with self.subTest(fill=bad), self.assertRaises(ValueError):
                compare_policies.parse_fill(bad)

    def test_the_command_fills_and_refuses_a_bad_fill(self):
        out = self.older_run("main_document_clear")
        printed = io.StringIO()
        with redirect_stdout(printed):
            self.assertEqual(compare_policies.main([str(out), "--fill", "main_document_clear=1.0"]), 0)
        self.assertIn(f"Filled `main_document_clear` on {len(ROWS)} documents", printed.getvalue())
        self.assertIn("doesn't reproduce the saved decision on: no-main-document", printed.getvalue())
        with redirect_stderr(io.StringIO()):
            self.assertEqual(compare_policies.main([str(out), "--fill", "document_type=1.0"]), 2)

    def test_the_command_prints_a_table_per_run(self):
        out = self.run_with({r["id"]: oracle_result(r) for r in ROWS})
        printed = io.StringIO()
        with redirect_stdout(printed):
            self.assertEqual(compare_policies.main([str(out), "--json", str(self.tmp / "c.json")]), 0)
        self.assertIn("| option-2 |", printed.getvalue())
        self.assertIn("reproduces every saved decision", printed.getvalue())
        self.assertEqual(len(json.loads((self.tmp / "c.json").read_text(encoding="utf-8"))["runs"]), 1)
