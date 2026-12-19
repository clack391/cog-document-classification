"""ask-guarded (#20): live decisions pass the output Guards before anyone uses
them. ask-composed is replaced by a stand-in that returns a saved result, so
no model or Workbench is needed. Personal data used here is built at run time."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import ask_guarded   # noqa: E402
import cog_core      # noqa: E402

ROUTES = {"invoice": "finance-review", "default": "operations-review"}


def bundle(**extra):
    return dict(json.loads((ROOT / "examples" / "sample-bundle.json").read_text(encoding="utf-8")), **extra)


def composed(change=None, source=None, **decision):
    """A stand-in for ask-composed: the sample answers, with the result edited."""
    def invoke(root, request):
        result = json.loads((ROOT / "examples" / "sample-result.json").read_text(encoding="utf-8"))
        if source:
            result["answer_source"] = source
        envelope = cog_core.finish(request, result, {"kind": "test"})
        envelope["task"] = "ask-composed"
        envelope["payload"]["decision"].update(decision)
        if change:
            change(envelope)
        return envelope
    return invoke


class AskGuarded(unittest.TestCase):
    def test_a_result_that_passes_every_guard_is_returned_as_it_came(self):
        envelope = ask_guarded.guarded(bundle(), composed())
        expected = composed()(ROOT, bundle())
        self.assertEqual(envelope["task"], "ask-guarded")
        self.assertTrue(envelope["ok"])
        self.assertEqual(envelope["payload"], expected["payload"])
        self.assertEqual(envelope["problems"], expected["problems"])

    def test_a_warning_keeps_the_result_and_is_added_to_its_problems(self):
        envelope = ask_guarded.guarded(bundle(), composed(source="llm-adapter"))
        self.assertTrue(envelope["ok"])
        self.assertIsNotNone(envelope["payload"])
        warned = [p for p in envelope["problems"] if p["check"] == "guard:calibrated-answers"]
        self.assertEqual([p["severity"] for p in warned], ["warning"])

    def assert_held_back(self, envelope, guard, secret):
        self.assertFalse(envelope["ok"])
        self.assertEqual(envelope["task"], "ask-guarded")
        self.assertEqual(envelope["error"]["code"], "guard-failed")
        self.assertIn(guard, envelope["error"]["detail"])
        self.assertIsNone(envelope["payload"])
        self.assertIn(("guard:" + guard, "error"), [(p["check"], p["severity"]) for p in envelope["problems"]])
        self.assertNotIn(secret, json.dumps(envelope))

    def test_copied_document_text_is_held_back(self):
        text = (ROOT / bundle()["path"]).read_text(encoding="utf-8")
        passage = " ".join(text.split())[:60]
        envelope = ask_guarded.guarded(bundle(), composed(reasons=["document_type invoice", passage]))
        self.assertTrue(len(passage) >= 30)
        self.assert_held_back(envelope, "no-document-text", passage)

    def test_a_personal_identifier_is_held_back(self):
        phone = "+44 20 " + "7946 0958"
        envelope = ask_guarded.guarded(bundle(), composed(reasons=["call " + phone]))
        self.assert_held_back(envelope, "no-personal-identifiers", phone)

    def test_a_route_the_caller_did_not_configure_is_held_back(self):
        envelope = ask_guarded.guarded(bundle(review_routes=ROUTES), composed(
            status="needs_review", document_type=None, tags=[], flags=["low-confidence"],
            reasons=["low confidence"], review_route="somewhere-else"))
        self.assert_held_back(envelope, "known-vocabulary", "somewhere-else")

    def test_every_failed_guard_is_named(self):
        phone = "+44 20 " + "7946 0958"
        envelope = ask_guarded.guarded(bundle(), composed(tags=["not_a_tag"], reasons=["call " + phone]))
        self.assertIn("no-personal-identifiers, known-vocabulary", envelope["error"]["detail"])

    def test_a_failed_call_is_returned_unchanged(self):
        failed = cog_core.envelope("ask-composed", False, error={"code": "answers-invalid", "detail": "x"})
        self.assertIs(ask_guarded.guarded(bundle(), lambda root, request: failed), failed)


class CommandLine(unittest.TestCase):
    def run_main(self, request, invoke):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out), \
                mock.patch.object(ask_guarded.composed_usage, "invoke", invoke):
            path = Path(tmp) / "bundle.json"
            path.write_text(json.dumps(request), encoding="utf-8")
            code = ask_guarded.main(["--request", str(path)])
        return code, json.loads(out.getvalue())

    def test_it_prints_the_guarded_envelope(self):
        code, value = self.run_main(bundle(), composed(reasons=["call +44 20 " + "7946 0958"]))
        self.assertEqual((code, value["ok"], value["error"]["code"]), (0, False, "guard-failed"))

    def test_an_error_before_the_call_is_reported_as_ask_composed_does(self):
        def no_workbench(root, request):
            raise ValueError("Install the public cog-workbench sibling in this workspace.")
        code, value = self.run_main(bundle(), no_workbench)
        self.assertEqual(code, 1)
        self.assertEqual(value, {"error": "Install the public cog-workbench sibling in this workspace."})

    def test_it_is_the_default_usage_interface_and_ask_composed_stays_declared(self):
        interfaces = {i["name"]: i for i in cog_core.MANIFEST["interfaces"]}
        self.assertEqual((interfaces["decide-guarded"]["task"], interfaces["decide-guarded"].get("default")),
                         ("ask-guarded", True))
        # Workbench activates a provider only for a Cog with an ask-composed usage interface.
        self.assertEqual((interfaces["decide"]["task"], interfaces["decide"]["audience"]), ("ask-composed", "usage"))
