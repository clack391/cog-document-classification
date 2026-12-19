"""Decision policy, model-free: each case edits the saved answers and checks
the decision code, not a model."""
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import cog_core      # noqa: E402
import extraction    # noqa: E402
import task_logic    # noqa: E402

TYPES = ("invoice", "contract", "resume", "support_ticket", "bank_statement", "other")


def bundle():
    return json.loads((ROOT / "examples" / "sample-bundle.json").read_text(encoding="utf-8"))


ISSUERS = ("bank_or_card_issuer", "supplier_or_seller", "lender", "employer",
           "investment_or_pension_provider", "anyone_else")


def result(top=None, confidence=None, issuer=None, **nouls):
    """The saved sample answers, with the top type, its confidence, the issuer
    and any yes/no answers (by question id) replaced."""
    value = json.loads((ROOT / "examples" / "sample-result.json").read_text(encoding="utf-8"))
    answer = value["answers"]["document_type"]
    if top:
        answer["choice"] = top
        rest = round(0.2 / (len(TYPES) - 1), 6)
        answer["probabilities"] = {t: (0.8 if t == top else rest) for t in TYPES}
    if confidence is not None:
        answer["confidence"] = confidence
    if issuer:
        value["answers"]["issuer"].update(choice=issuer, confidence=0.88,
                                          probabilities={i: (0.9 if i == issuer else 0.02) for i in ISSUERS})
    for qid, probability in nouls.items():
        value["answers"][qid]["noul"] = probability
    return value


ROUTES = {"invoice": "finance-review", "bank_statement": "finance-review",
          "contract": "legal-review", "default": "operations-review"}


def run(r, text=None, routes=None):
    """Decide on the sample bundle, or on `text` written to a file of its own,
    with the caller's review routes if given."""
    document = bundle()
    if routes is not None:
        document["review_routes"] = routes
    with tempfile.TemporaryDirectory() as tmp:
        if text is not None:
            path = Path(tmp) / "document.txt"
            path.write_text(text, encoding="utf-8")
            document["path"] = str(path)
        envelope = cog_core.finish(document, r, {"kind": "test"})
    assert envelope["ok"], envelope
    return envelope["payload"]["decision"], envelope["problems"]


class Classified(unittest.TestCase):
    def test_sample_invoice_is_classified_cleanly(self):
        decision, problems = run(result())
        self.assertEqual(problems, [])
        self.assertEqual((decision["status"], decision["document_type"]), ("classified", "invoice"))
        self.assertEqual(decision["tags"], ["contains_financial_amounts", "time_sensitive"])
        self.assertEqual(decision["flags"], [])

    def test_confidence_at_the_threshold_is_enough(self):
        decision, _ = run(result(confidence=task_logic.MIN_TYPE_CONFIDENCE))
        self.assertEqual(decision["status"], "classified")

    def test_a_type_tag_is_reported_only_with_its_own_type(self):
        decision, _ = run(result(top="support_ticket", tag_ticket_urgent=0.8,
                                 tag_invoice_reminder=0.8, tag_contains_financial_amounts=0.1))
        self.assertIn("ticket_urgent", decision["tags"])
        self.assertNotIn("invoice_reminder", decision["tags"])

    def test_a_bank_statement_is_classified_with_general_tags_only(self):
        decision, problems = run(result(top="bank_statement", issuer="bank_or_card_issuer",
                                        tag_contains_personal_data=0.9, tag_time_sensitive=0.1))
        self.assertEqual(problems, [])
        self.assertEqual((decision["status"], decision["document_type"]), ("classified", "bank_statement"))
        self.assertEqual(decision["tags"], ["contains_personal_data", "contains_financial_amounts"])

    def test_the_issuer_only_matters_for_a_bank_statement(self):
        decision, _ = run(result(top="other", issuer="lender"))
        self.assertEqual((decision["status"], decision["document_type"]), ("classified", "other"))

    def test_text_at_the_word_floor_is_enough(self):
        decision, _ = run(result(), text=" ".join(["word"] * task_logic.MIN_WORDS))
        self.assertEqual(decision["status"], "classified")

    def test_numbers_are_not_words_but_cjk_characters_are(self):
        self.assertEqual(task_logic.word_count("Page 2 of 2"), 2)
        self.assertEqual(task_logic.word_count("Total GBP 40.00, invoice 12"), 3)
        self.assertEqual(task_logic.word_count("这是一份合同"), 6)

    def test_words_are_counted_whole_in_every_script(self):
        self.assertEqual(task_logic.word_count("I am a cat"), 4)
        # Korean separates words with spaces: 8 words, not 23 syllables.
        self.assertEqual(task_logic.word_count("이 계약서는 양 당사자 간의 비밀유지 의무를 규정합니다"), 8)
        # Hindi vowel signs are combining marks; they don't split a word.
        self.assertEqual(task_logic.word_count("यह एक चालान है जिसमें कुल राशि दी गई है"), 10)

    def test_a_tag_needs_the_tag_threshold(self):
        decision, _ = run(result(tag_signed=task_logic.TAG_THRESHOLD - 0.01))
        self.assertNotIn("signed", decision["tags"])
        decision, _ = run(result(tag_signed=task_logic.TAG_THRESHOLD))
        self.assertIn("signed", decision["tags"])


class NeedsReview(unittest.TestCase):
    def assert_review(self, r, flag, text=None):
        decision, problems = run(r, text)
        self.assertEqual(decision["status"], "needs_review")
        self.assertIsNone(decision["document_type"])
        self.assertIn(flag, decision["flags"])
        self.assertTrue(decision["reasons"])
        warnings = [p for p in problems if p["check"] == "needs-review"]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]["severity"], "warning")
        self.assertFalse([p for p in problems if p["severity"] == "error"], problems)
        return decision

    def test_low_confidence(self):
        decision = self.assert_review(result(confidence=0.84), "low-confidence")
        self.assertEqual(decision["confidence"], 0.84)

    def test_illegible_text(self):
        self.assert_review(result(text_legible=0.2), "illegible-text")

    def test_no_clear_main_document(self):
        self.assert_review(result(main_document_clear=0.2, tag_multiple_documents=0.9), "no-main-document")

    def test_several_documents_with_a_clear_main_one_are_classified(self):
        decision, _ = run(result(main_document_clear=0.9, tag_multiple_documents=0.9))
        self.assertEqual(decision["status"], "classified")
        self.assertIn("multiple_documents", decision["tags"])

    def test_too_little_text(self):
        decision = self.assert_review(result(), "illegible-text", text="Page 2 of 2")
        self.assertIn("2 words", decision["reasons"][0])
        self.assert_review(result(), "illegible-text", text=" ".join(["word"] * (task_logic.MIN_WORDS - 1)))

    def test_too_little_and_illegible_text_give_one_flag_and_both_reasons(self):
        decision = self.assert_review(result(text_legible=0.1), "illegible-text", text="Page 2 of 2")
        self.assertEqual(decision["flags"], ["illegible-text"])
        self.assertEqual(len(decision["reasons"]), 2)

    def test_a_bank_statement_from_someone_other_than_a_bank(self):
        for issuer in ISSUERS[1:]:
            with self.subTest(issuer=issuer):
                decision = self.assert_review(result(top="bank_statement", issuer=issuer), "signals-disagree")
                self.assertIn(f"the issuer is {issuer}", " ".join(decision["reasons"]))

    def test_a_strong_tag_for_another_type(self):
        self.assert_review(result(top="other", tag_contract_nda=0.95), "signals-disagree")

    def test_an_invoice_without_amounts(self):
        self.assert_review(result(tag_contains_financial_amounts=0.1), "invoice-without-amounts")

    def test_review_reports_general_tags_only(self):
        decision = self.assert_review(result(confidence=0.5, tag_invoice_reminder=0.9), "low-confidence")
        self.assertIn("contains_financial_amounts", decision["tags"])
        self.assertNotIn("invoice_reminder", decision["tags"])

    def test_every_reason_is_kept(self):
        decision = self.assert_review(result(confidence=0.5, text_legible=0.1), "low-confidence")
        self.assertEqual(decision["flags"], ["low-confidence", "illegible-text"])
        self.assertEqual(len(decision["reasons"]), 2)


class ReviewRouting(unittest.TestCase):
    """#5: the caller names a reviewer queue per type; the Cog only names it."""

    def route(self, r):
        decision, problems = run(r, routes=ROUTES)
        self.assertEqual(decision["status"], "needs_review")
        self.assertEqual([p for p in problems if p["severity"] == "error"], [])
        return decision["review_route"]

    def test_a_document_in_review_goes_to_the_queue_for_its_most_likely_type(self):
        self.assertEqual(self.route(result(top="invoice", confidence=0.5)), "finance-review")
        self.assertEqual(self.route(result(top="contract", confidence=0.5)), "legal-review")

    def test_a_type_without_a_queue_goes_to_default(self):
        self.assertEqual(self.route(result(top="resume", confidence=0.5)), "operations-review")
        self.assertEqual(self.route(result(top="other", confidence=0.5)), "operations-review")

    def test_a_flag_that_makes_the_type_untrustworthy_wins(self):
        # Each is combined with low confidence, which alone would route by type.
        for flagged in (dict(text_legible=0.1), dict(main_document_clear=0.1), dict(tag_contract_nda=0.95)):
            with self.subTest(**flagged):
                decision, _ = run(result(top="invoice", confidence=0.5, **flagged), routes=ROUTES)
                self.assertIn("low-confidence", decision["flags"])
                self.assertEqual(decision["review_route"], "operations-review")
        decision, _ = run(result(top="bank_statement", issuer="lender"), routes=ROUTES)
        self.assertEqual((decision["flags"], decision["review_route"]), (["signals-disagree"], "operations-review"))
        decision, _ = run(result(), text="Page 2 of 2", routes=ROUTES)
        self.assertEqual(decision["review_route"], "operations-review")

    def test_an_invoice_without_amounts_stays_with_its_type(self):
        self.assertEqual(self.route(result(tag_contains_financial_amounts=0.1)), "finance-review")

    def test_no_route_when_classified_or_unconfigured(self):
        decision, problems = run(result(), routes=ROUTES)
        self.assertEqual((decision["status"], decision["review_route"], problems), ("classified", None, []))
        decision, _ = run(result(confidence=0.5))
        self.assertEqual((decision["status"], decision["review_route"]), ("needs_review", None))

    def test_routes_are_never_sent_to_the_model(self):
        request = dict(bundle(), review_routes=ROUTES)
        state = cog_core.prepare(request)["task"]["state"]
        self.assertEqual(list(state), ["text"])
        self.assertNotIn("review", json.dumps(cog_core.prepare(request)["task"]))

    def test_invalid_routes_are_refused_at_the_input(self):
        for routes in ({"invoice": "finance-review"},                      # no default
                       {"default": "ops", "receipt": "finance-review"},   # not a type
                       {"default": "07700900123"},                         # a phone number
                       {"default": "Finance Review"},                      # a name
                       {"default": "jo@example.com"},                      # an email address
                       {"default": "q" * 65}):                             # too long
            with self.subTest(routes=routes):
                request = dict(bundle(), review_routes=routes)
                self.assertTrue([p for p in cog_core.validate_input(request) if p["severity"] == "error"])
                with self.assertRaises(ValueError):
                    cog_core.prepare(request)

    def test_check_output_catches_a_wrong_route(self):
        decision, _ = run(result(confidence=0.5), routes=ROUTES)
        payload = {"decision": decision}
        routed = dict(bundle(), review_routes=ROUTES)
        cases = {"only a document in review": dict(status="classified", document_type="invoice"),
                 "not one of the caller's queues": dict(review_route="someone-else"),
                 "has none": dict(review_route=None)}
        for message, change in cases.items():
            with self.subTest(change=change):
                payload["decision"] = dict(decision, **change)
                details = [p["detail"] for p in task_logic.check_output(payload, routed)]
                self.assertTrue(any(message in d for d in details), details)


class Inputs(unittest.TestCase):
    """Decision 4 (#2): the input names a file by path, and the Cog reads it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def file(self, name, data):
        path = self.tmp / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return {"document_id": "doc-1", "path": str(path)}

    def refusal(self, request):
        """The input errors for a request, checked to refuse the run."""
        problems = cog_core.validate_input(request)
        errors = [p["detail"] for p in problems if p["severity"] == "error"]
        self.assertTrue(errors, problems)
        with self.assertRaises(ValueError):
            cog_core.prepare(request)
        return " ".join(errors)

    def test_only_the_text_is_sent_to_the_model(self):
        task = cog_core.prepare(bundle())["task"]
        text = (ROOT / bundle()["path"]).read_text(encoding="utf-8")
        self.assertEqual(task["state"], {"text": text})

    def test_a_relative_path_is_relative_to_the_cogs_folder(self):
        here = os.getcwd()
        try:
            os.chdir(self.tmp)
            self.assertEqual(cog_core.validate_input(bundle()), [])
        finally:
            os.chdir(here)

    def test_an_absolute_path_and_markdown_are_read(self):
        request = self.file("notes.md", "# Invoice\n\nTotal due: GBP 12.00\n")
        self.assertEqual(cog_core.validate_input(request), [])
        self.assertEqual(cog_core.prepare(request)["task"]["state"], {"text": "# Invoice\n\nTotal due: GBP 12.00\n"})

    def test_a_byte_order_mark_is_not_part_of_the_text(self):
        request = self.file("bom.txt", b"\xef\xbb\xbfINVOICE")
        self.assertEqual(cog_core.prepare(request)["task"]["state"], {"text": "INVOICE"})

    def test_line_endings_are_the_same_on_every_system(self):
        for name, data in {"crlf.txt": b"INVOICE\r\nTotal\r\n", "cr.txt": b"INVOICE\rTotal\r"}.items():
            with self.subTest(name=name):
                self.assertEqual(cog_core.prepare(self.file(name, data))["task"]["state"], {"text": "INVOICE\nTotal\n"})

    def test_the_old_text_input_is_refused_by_the_schema(self):
        with self.assertRaises(ValueError):
            cog_core.prepare({"document_id": "doc-1", "text": "INVOICE"})

    def test_a_missing_file_is_refused_without_repeating_its_path(self):
        request = {"document_id": "doc-1", "path": str(self.tmp / "cv-jo-bloggs.txt")}
        self.assertNotIn("bloggs", self.refusal(request))
        self.assertNotIn("bloggs", self.refusal(dict(request, path=str(self.tmp))))   # a folder

    def test_blank_text_is_refused(self):
        self.assertIn("no text", self.refusal(self.file("blank.txt", "   \n ")))

    @unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("pypdf", "pypdfium2", "docx", "PIL")),
                         "the extraction libraries are not installed here; pixi installs them")
    def test_broken_files_of_each_format_are_refused(self):
        # Detected from the content, so a misleading extension changes nothing.
        cases = {"PDF": b"%PDF-1.7\n", "image": b"\x89PNG\r\n\x1a\n....", "image ": b"\xff\xd8\xff\xe0...."}
        for kind, data in cases.items():
            with self.subTest(kind=kind):
                self.assertIn(kind.strip(), self.refusal(self.file("document.txt", data)))
        docx = self.tmp / "letter.txt"
        with zipfile.ZipFile(docx, "w") as archive:
            archive.writestr("word/document.xml", "<w:document/>")
        self.assertIn("DOCX", self.refusal({"document_id": "doc-1", "path": str(docx)}))

    def test_old_word_files_are_refused(self):
        data = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(64)
        self.assertIn(".doc", self.refusal(self.file("cv.doc", data)))

    def test_other_binary_files_are_refused(self):
        for name, data in {"latin1.txt": "Caf\xe9".encode("latin-1"), "nul.txt": b"abc\x00def",
                           "archive.zip": b"PK\x03\x04 not really a zip"}.items():
            with self.subTest(name=name):
                self.assertIn("not", self.refusal(self.file(name, data)))

    def test_a_file_over_the_size_limit_is_refused(self):
        request = self.file("big.txt", "x" * 101)
        with mock.patch.object(extraction, "MAX_FILE_BYTES", 100):
            self.assertIn("over the limit", self.refusal(request))

    def test_long_text_is_trimmed_with_a_warning(self):
        text = "INVOICE " * 2000
        request = self.file("long.txt", text)
        problems = cog_core.validate_input(request)
        self.assertEqual([(p["check"], p["severity"]) for p in problems], [("text-trimmed", "warning")])
        state = cog_core.prepare(request)["task"]["state"]
        self.assertEqual(state, {"text": text[:extraction.MAX_TEXT_CHARS]})

    def test_text_at_the_limit_is_not_trimmed(self):
        request = self.file("exact.txt", "x" * extraction.MAX_TEXT_CHARS)
        self.assertEqual(cog_core.validate_input(request), [])


class ContractDocument(unittest.TestCase):
    def test_cog_md_states_the_thresholds_decide_uses(self):
        text = (ROOT / "COG.md").read_text(encoding="utf-8")
        stated = {name: float(value) for name, value in re.findall(r"`([A-Z_]+)` = ([0-9]+(?:\.[0-9]+)?)", text)}
        # Every threshold in the decision code, so one added only to the code fails too.
        used = {name: value for name, value in vars(task_logic).items()
                if name.isupper() and isinstance(value, (int, float)) and not isinstance(value, bool)}
        self.assertEqual(stated, used, "COG.md must state every threshold in src/task_logic.py, with its value")


if __name__ == "__main__":
    unittest.main()
