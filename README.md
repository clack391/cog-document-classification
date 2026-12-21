# cog-document-classification

A Cog that classifies one incoming business document, built on the
[cogcloud-ai Cog / Op Builder suite](https://github.com/cogcloud-ai/cog-op-builder).

A System One model answers a fixed set of typed questions about the document's
text. The Cog's own code then assigns one type (`invoice`, `contract`,
`resume`, `support_ticket`, `bank_statement` or `other`), adds tags from a fixed vocabulary, and
reports the model's confidence. Any document it cannot classify reliably is
marked `needs_review`, with reasons.

The Cog takes the path of the document's file (decision 4). It reads plain
text, markdown, PDF, DOCX, PNG and JPEG, with OCR for scans (#3).

It is a **decision Cog**, created with cog-smith's decision template
(`smith new --class decision`). The model answers narrow questions; the policy
(thresholds, tags, escalation) is plain code in `src/task_logic.py` that we can
read and test.

## Status

Phase 1 is done: decision 4 (#2) settled the input format. In Phase 2 the
model is connected: the Cog runs live with local Qwen, with three local
changes to the suite (#6). Extraction is next. Much of Phases 3 and 4 is done
early: the decision policy, the Guards, the benchmark set and its first live
runs. The package
passes Smith's checks and its offline tests on the suite's current pins, and
CI runs both on Linux and macOS for every push.

**What works**
- [`COG.md`](COG.md), the human-readable contract: what the Cog decides, its
  questions and thresholds, the review rules, the Guards, and what it doesn't
  do.
- The confirmed taxonomy: the [Frame](taxonomy/document-taxonomy.frame.md) and
  the 20 questions in `context/questions.json` built from it.
- A first decision policy in `src/task_logic.py`:
  - the type is assigned at confidence 0.85 or above, and tags at 0.7;
  - low confidence, illegible or too little text, no clear main document, a
    bank statement not issued by a bank, card issuer or payment provider, or
    contradicting answers send the document to review;
  - review is also reported to workflows as a warning.
- Tests that keep the Frame, the questions, the policy and the output schema in
  agreement.
- Guards that check results independently of the Cog, and a repository Guard. See
  [Guards](#guards).
- The [benchmark set](benchmarks/README.md): 94 labeled synthetic documents
  covering every Frame rule and tag, with a runner, a scorer and a threshold sweep.
  The latest live run gave 2.1% silent errors and sent 12.8% to a person, against
  targets of 2% and 15%; see [Live results](benchmarks/README.md#live-results).
- Live runs with local Qwen (Qwen3-4B with thinking) through the System One
  adapter, as decision 2 chose. The suite needed three local changes, which are in
  [Running local Qwen](docs/suite-notes.md#running-local-qwen).

**What is provisional**
- The extraction limits (8,000 characters, 10 OCR pages, 150 seconds of OCR,
  25 MB) are starting points, to be tuned on live runs.
- The thresholds are placeholders. With local Qwen they can't be tuned
  usefully, because its confidence is almost always 1.0; a calibrated model
  such as Jev would make tuning meaningful (#8).

**Review works by flagging (decision 6):** a document the Cog is unsure of is
marked `needs_review` with its reasons and a warning, and whichever workflow
uses the result sends it to a person. Who reviews will be configurable:
whoever deploys the Cog maps each document group to a reviewer queue, with a
default (#5).

See the [proposal](docs/proposal.md) for the plan, the phases and the open
decisions.

## Layout

| Path | What it is | Owner |
|---|---|---|
| `taxonomy/` | The taxonomy Frame (the source of truth) and its notes | Precious |
| `context/questions.json` | The questions the model answers, built from the Frame | Precious |
| `src/task_logic.py`: `decide` and the thresholds | The confidence and review policy | Precious |
| `tests/test_policy.py`, `tests/test_frame_sync.py` | Tests for the policy and the taxonomy | Precious |
| `guards/` | The output Guards and the repository Guard | Precious |
| `tests/test_guards.py` | Tests for the Guards | Precious |
| `benchmarks/` | Labeled synthetic documents, the runner, the scorer and the targets | Precious |
| `tests/test_benchmarks.py` | Tests for the benchmark set and its scoring | Precious |
| `COG.md` | The human-readable contract | Francis |
| `pixi.toml`, `pixi.lock` | Environment, `[tool.cog]` manifest and pinned dependencies for Linux x86-64 and Apple Silicon | Francis |
| `context/input-schema.json`, `context/output-schema.json` | The input and output contracts | Francis, with Precious for the decision fields |
| `src/task_logic.py`: `check_input` and `state` | Input checks and the extraction hookup | Francis |
| `src/extraction.py` | Reading each file format into text, with OCR for scans | Francis |
| `tests/test_cog.py` | Package and contract tests | Francis |
| `docs/` | The proposal and notes on the suite | Both; Precious leads stakeholder updates |
| `scripts/powershift-check.sh` | Builds and checks the Cog in a fresh folder, as a PowerShift job | Francis |

Every other file in `src/` is Smith machinery: never edit it. All tests run
offline and need no model.

## Getting started

You need Git, Python 3.11 or newer, and [Pixi](https://pixi.sh). The suite's
CI uses Pixi v0.84.1, and this Cog needs v0.82.1 or newer. This Cog must sit next to the suite's components in one
workspace folder, because its live entry point looks for `../cog-workbench`.

```bash
mkdir cog-workspace && cd cog-workspace
git clone https://github.com/cogcloud-ai/cog-op-builder.git
git -C cog-op-builder checkout d6beeba96ffb0767e0f3574a676c94267ee30ba1
python3 cog-op-builder/scripts/bootstrap.py
git clone https://github.com/clack391/cog-document-classification.git
cd cog-document-classification
pixi install
pixi run test
pixi run check
```

Smith's full package check, run from `cog-smith`:

```bash
cd ../cog-smith
pixi install
pixi run check -- ../cog-document-classification --tests
```

Working without a model, from this Cog's folder:

```bash
cd ../cog-document-classification
pixi run prepare -- --bundle examples/sample-bundle.json
pixi run replay -- --bundle examples/sample-bundle.json --result examples/sample-result.json
```

`prepare` shows what would be sent to the model. `replay` decides from saved
answers.

On [PowerShift](https://powershift.openteams.app), the Cog is built and
checked by the job `cog-document-classification-check`, a bash job (template
"jobs-command"). It clones a branch (`ref`, default `main`) and runs that
branch's [`scripts/powershift-check.sh`](scripts/powershift-check.sh), which
installs the Cog from the lock file and runs every test and the replay tests,
with no model. The job's short launcher command is in the script's header. The
same script runs anywhere with bash and pixi.

Live runs need a model provider admitted in cog-workbench. We use local Qwen
through the System One adapter (decision 2); the setup and the three local
changes it needs are in [Running local Qwen](docs/suite-notes.md#running-local-qwen).
The fallbacks are TypeSafe's Jev in the cloud, and Kev, an open-weight Jev-like
model; see the proposal. Live decisions go through `pixi run ask-guarded`,
which runs the output Guards on each result and holds back any result a Guard
fails. Until a provider is activated, it stops with an error that `.op-composition.json` is missing. That file is
written when Workbench activates a provider for this Cog.

## Guards

Guards check the Cog's results independently of the Cog. They read the
[Frame](taxonomy/document-taxonomy.frame.md), the input and the result, and
nothing from the Cog's own code. The Frame's Guards section lists each check
and what happens when it fails:

| Guard | Checks | On failure |
|---|---|---|
| `no-document-text` | The result repeats no passage of the document | Fail |
| `no-personal-identifiers` | The result holds no email addresses, phone, card or IBAN numbers, or US Social Security numbers. The caller's own document ID isn't checked, as long as it matches the input. | Fail |
| `known-vocabulary` | Types and tags come from the Frame, type tags appear only with their own type, a result in review has no type and at least one reason, and a review route is one the caller configured, on a result in review | Fail |
| `review-is-visible` | A result in review is reported as a warning | Fail |
| `calibrated-answers` | The answers came from a calibrated System One model, not an LLM | Warn |

A separate repository Guard checks every file Git doesn't ignore, including new
ones before they're committed. It looks for credentials, keys and `.env` files,
and for personal identifiers in sample, test and benchmark data. Reserved
fictional contact details (`example.com` emails, UK drama numbers, US
555-01xx) are allowed in that data.
CI runs both on every push; the output Guards check the sample result, and
every benchmark run checks every document. The Op layer can't run Guards, so
live decisions go through `pixi run ask-guarded`, which runs the output
Guards and holds back any result a Guard fails (#20). `ask-composed` gives the
unchecked result. To run the Guards yourself:

```bash
pixi run python guards/repo_guard.py
pixi run replay -- --bundle examples/sample-bundle.json --result examples/sample-result.json > envelope.json
pixi run python guards/result_guard.py --bundle examples/sample-bundle.json --envelope envelope.json
```

Only synthetic or public documents go in this repo. Real documents stay out of
the repo and out of AI tools.

## Team

- **Precious:** taxonomy, quality criteria, the confidence policy and
  escalation, and benchmarks.
- **Francis:** package engineering, the work contract, and extraction.

## How we work

`main` is protected, and the rules apply to both of us:
- Work on a branch, then open a pull request.
- No approval is required: the author can merge their own pull request. Ask
  the other person for a review when you want one.
- Both CI checks, on Linux and macOS, must pass before merging.
- No direct pushes or force-pushes to `main`.
- Squash and merge when a pull request has review-fix commits, so `main` gets
  one clear commit. Rebase and merge when each commit stands on its own.
- Only synthetic or public documents go in the repo. See [Guards](#guards) and
  the [benchmark rules](benchmarks/README.md#rules).
- No Claude co-author lines in commits or pull requests.

## Documents

- [Proposal (v2)](docs/proposal.md)
- [Taxonomy Frame](taxonomy/document-taxonomy.frame.md) and [taxonomy notes](taxonomy/README.md)
- [Notes on the suite](docs/suite-notes.md)
- [Integration notes](docs/integration.md): calling the Cog from a workflow, the result, flags, review routing and Guards
- [Benchmark set](benchmarks/README.md): plan, labeling, targets and how to run it

## License

Our own code and documents are licensed under [Apache-2.0](LICENSE). Smith
supplied the starter templates and machinery in `src/` and `scripts/`, under
Apache-2.0; see [LICENSE.smith](LICENSE.smith), [NOTICE.smith](NOTICE.smith)
and [LICENSING.md](LICENSING.md).
