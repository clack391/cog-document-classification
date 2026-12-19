"""Live decisions, checked by the output Guards before anyone uses them (#20).

    pixi run ask-guarded -- --request bundle.json

Asks the model through ask-composed (scripts/composed_usage.py, Workbench's
adapter, used as it is), then runs guards/result_guard.py on the result:

- every Guard passes: the result is returned as it came;
- a Guard warns: the result is returned, with the warning added to its
  problems;
- a Guard fails: the result is held back. The call returns a failed envelope
  (error code `guard-failed`) with no payload, so nothing the Guards caught,
  such as copied text or a phone number, reaches the caller. The problems say
  which Guards failed, and the document goes to a person.

A call that failed before any result existed is returned unchanged. An error
before the call, such as no activated provider, prints {"error": ...} and
exits 1, as ask-composed does.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "guards"))
sys.path.insert(0, str(ROOT / "scripts"))

import cog_core        # noqa: E402
import composed_usage  # noqa: E402
import result_guard    # noqa: E402

TASK = "ask-guarded"


def guarded(bundle, invoke=None):
    """The envelope for one live decision, after the output Guards ran on it.
    `invoke` is ask-composed's, unless a test gives another."""
    envelope = (invoke or composed_usage.invoke)(ROOT, bundle)
    if not isinstance(envelope, dict) or envelope.get("ok") is not True:
        return envelope   # no result to check or hold back
    report = result_guard.run(bundle, envelope)
    failed = [r for r in report["guards"] if r["status"] == "fail"]
    warned = [r for r in report["guards"] if r["status"] == "warn"]
    problems = list(envelope.get("problems") or [])
    problems += [cog_core.problem(f"guard:{r['guard']}", r["detail"], "warning") for r in warned]
    if failed:
        problems += [cog_core.problem(f"guard:{r['guard']}", r["detail"]) for r in failed]
        names = ", ".join(r["guard"] for r in failed)
        return cog_core.envelope(TASK, False, problems=problems, binding=envelope.get("binding"),
                                 error={"code": "guard-failed",
                                        "detail": f"held back for a person: the output Guards failed ({names})"})
    return dict(envelope, task=TASK, problems=problems)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--request", "--bundle", dest="request", required=True)
    args = parser.parse_args(argv)
    try:
        envelope = guarded(json.loads(Path(args.request).read_text(encoding="utf-8")))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        # As in ask-composed: an invocation failure, never a model result.
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(envelope))
    return 0


if __name__ == "__main__":
    sys.exit(main())
