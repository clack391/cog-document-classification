import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

class TestRecordedDecisions(unittest.TestCase):
    def test_replay(self):
        cases = sorted(case for case in Path(__file__).parent.iterdir() if case.is_dir())
        self.assertTrue(cases, "No recorded elements to replay")
        for case in cases:
            with self.subTest(element=case.name):
                call = subprocess.run([sys.executable, str(ROOT / "src/cog_cli.py"),
                    "replay", "--bundle", str(case / "bundle.json"),
                    "--result", str(case / "result.json")],
                    cwd=ROOT, capture_output=True, text=True)
                self.assertEqual(call.returncode, 0, call.stdout + call.stderr)
                env = json.loads(call.stdout)
                self.assertTrue(env["ok"], env)
                self.assertEqual(env["payload"]["decision"],
                    json.loads((case / "decision.json").read_text()))
