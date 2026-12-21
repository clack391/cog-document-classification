---
type: cog [0.1]
name: cog-document-classification
description: "Decision Cog. Classifies one business document as an invoice, contract, resume, support ticket, bank statement or other, with tags and the model confidence, and flags uncertain or unreadable documents for review. A System One model answers its typed questions; its code makes the decision."
version: "1.0.0"
license: Apache-2.0
publisher: OpenTeams
manifest: pixi.toml
manifest_schema: openteams/cog-manifest [0.1]
---

# Document Classification

## Purpose

Classifies one business document as an invoice, contract, resume, support ticket, bank statement or other, with tags and the model confidence, and flags uncertain or unreadable documents for review.

It is the front door for incoming documents. Before a downstream workflow can
process an invoice, route a ticket or assess a candidate, it needs to know
what the document is. This Cog gives it one type, tags from a fixed
vocabulary and the model's confidence, so the workflow can route on them. When
the type can't be assigned reliably, the Cog says so and gives its reasons
instead of guessing.

A run is done when the result is either `classified`, with one type, or
`needs_review`, with no type and at least one stated reason.

The types, tags and boundary rules are defined in the taxonomy Frame,
[`taxonomy/document-taxonomy.frame.md`](taxonomy/document-taxonomy.frame.md).
Where this file and the Frame disagree, the Frame is right.

## Supported work

**Input.** One document: the caller's `document_id` and the `path` of its
file (`context/input-schema.json`), absolute or relative to the Cog's folder.
The Cog reads the file and detects its format from the content, not the
name. The `document_id` is echoed in the result and never sent to the model.
Neither is the filename, which is never repeated in the result either,
because filenames are often wrong and can contain personal data.

Optionally, the input gives `review_routes`: the reviewer queue for each
document type, with a required `default`. Any of the six types can be a key,
including `other`; no other key is allowed. Queue IDs start with a lowercase
letter, use only lowercase letters, digits, `.`, `_` and `-`, and have at most
64 characters. They name queues, not people: the workflow maps each queue to
its reviewers. Routes are never sent to the model.

These are refused with an input error: a missing or unreadable file, a file
over 25 MB, a file with no text or only whitespace, a format the Cog doesn't
read, a `document_id` over 200 characters, and review routes that break the
rules above. Only the first 8,000
characters of text are sent to the model; when more was cut, the result
carries a `text-trimmed` warning.

**Questions.** A System One model answers 20 questions about the text,
declared in `context/questions.json`:

| Question | Type | Asks |
|---|---|---|
| `document_type` | choice: `invoice` / `contract` / `resume` / `support_ticket` / `bank_statement` / `other` | What the document is for, judged by its purpose, not its topics |
| `text_legible` | noul | Does the text read as a coherent document rather than garbled OCR output or fragments? |
| `main_document_clear` | noul | Is the text one document, or is one of the documents in it clearly the one the file is for? |
| `tag_<tag>`, one per tag | noul | Does this tag's statement clearly hold? |
| `issuer` | choice: `bank_or_card_issuer` / `supplier_or_seller` / `lender` / `employer` / `investment_or_pension_provider` / `anyone_else` | Who issued the document, judged by who sent it and what the account is for, not by its layout |

The 16 tag questions cover these tags:

- **General tags**, which can apply to any type: `contains_personal_data`,
  `contains_financial_amounts`, `time_sensitive`, `signed`,
  `draft_or_template`, `multiple_documents`, `non_english`.
- **Type tags**, reported only with their own type:
  - `invoice`: `invoice_reminder`, `invoice_credit_note`;
  - `contract`: `contract_nda`, `contract_employment`, `contract_amendment`;
  - `support_ticket`: `ticket_urgent`, `ticket_complaint`, `ticket_billing`,
    `ticket_bug_report`.

  `resume`, `bank_statement` and `other` have no type tags.

**Decision.** `decide` in `src/task_logic.py` turns the answers into the
result. It takes the `document_type` choice as the type, unless one of these
review rules applies:

| Rule | Threshold | Flag |
|---|---|---|
| The type's confidence is below the minimum | `MIN_TYPE_CONFIDENCE` = 0.85 | `low-confidence` |
| `text_legible` is below the minimum | `MIN_LEGIBLE` = 0.5 | `illegible-text` |
| `main_document_clear` is below the minimum: no document is clearly the main one | `MIN_MAIN_DOCUMENT` = 0.5 | `no-main-document` |
| The text has fewer words than the minimum, counted by the code, not the model | `MIN_WORDS` = 20 | `illegible-text` |
| A type tag for a different type than the chosen one is this strong | `CONTRADICTION` = 0.9 | `signals-disagree` |
| The type is `bank_statement` but the `issuer` choice is not `bank_or_card_issuer` | none | `signals-disagree` |
| The type is `invoice` but `contains_financial_amounts` is below the minimum | `INVOICE_MIN_AMOUNTS` = 0.3 | `invoice-without-amounts` |

The confidence is the `document_type` answer's confidence, not the top
option's probability.

For `MIN_WORDS`, a word is a piece of text between spaces that holds a letter,
so numbers don't count. In Chinese and Japanese script, which don't separate
words with spaces, each character counts as a word. Thai and other scripts
without spaces are undercounted, so a short document in them can go to review.

A tag applies when its answer is at or above `TAG_THRESHOLD` = 0.7. A
classified document gets the general tags and its own type's tags that pass.
A document in review gets only the general tags that pass.

These thresholds are provisional starting values. They'll be tuned on the
[benchmark set](benchmarks/README.md) (#8), against the targets in
`benchmarks/targets.json`.

Eleven live decisions from local Qwen are saved as replay tests in
`tests/fixtures/live-qwen-cpu/`. Every test run replays their recorded answers
without a model and fails if `decide` now decides any of them differently, so
a change to a threshold or rule shows which real answers it affects. See
[the suite notes](docs/suite-notes.md#on-a-cpu-and-the-replay-fixtures-8).

**Output.** The result's `decision` holds:

- `document_id`;
- `status`: `classified` or `needs_review`;
- `document_type`: the type, or `null` in review;
- `confidence`;
- `tags`;
- `flags`;
- `reasons`, as plain statements of the evidence;
- `file`: facts about the file and how its text was read (decision 3):
  `format`, `size_bytes`, `page_count` (null for text and DOCX), `sha256`,
  `ocr_used` and `text_trimmed`. Never the file's content or its name;
- `review_route`: the caller's queue for a document in review, or `null` when
  the document is classified or no routes were given.

The payload also carries every typed answer and `answered_by`, so any result
can be traced and replayed. `context/output-example.json` shows a complete
result.

**Review: flag and route.** A document the Cog is unsure of is marked
`needs_review`, with no type, its flags and its reasons. `check_output` also
reports it as a `needs-review` warning, so no workflow or Gate can pass it as
clean. Whichever workflow uses the result sends it to a person. The Cog itself
never pauses for a person, and there is no Op with a human approval Gate.

**Who reviews: review routes (#5).** Whoever deploys the Cog decides who
reviews each document group, through `review_routes`. When routes are given,
a document in review goes to the queue for its most likely type (the model's
top choice), or to `default` when that type has no queue. A flag that makes
the type untrustworthy wins: with `illegible-text`, `signals-disagree` or
`no-main-document`, the document goes to `default`, even when it is also
`low-confidence`. An `invoice-without-amounts` document stays with the
invoice queue. The Cog only names the queue; the workflow delivers the
document.

What the reviewer sees comes from the result: the document ID, the flags, the
reasons (which state the most likely type and its confidence), the tags, the
file facts and the queue. The result never holds the document's text; the
reviewer opens the document from the workflow's own store, by its ID.

The workflow records the reviewer's decision, not the Cog: it keeps the Cog's
whole result next to the reviewer's type and tags, and when they decided. Then
counts such as how often each flag led to a different type can inform
threshold tuning (#8). Real documents never go into the benchmark set.

Routing by the most likely type means a document will sometimes land in the
wrong queue, so the workflow must let a reviewer move it to another queue.

`other` is a real type for documents outside the taxonomy. It is never used
as a fallback when the Cog is unsure. An unsure result goes to review instead.

**Guards.** The Frame's Guards section defines five checks that every result
should pass. They're independent of this Cog's code:

| Guard | Checks | On failure |
|---|---|---|
| `no-document-text` | The result repeats no passage of the document | Fail |
| `no-personal-identifiers` | The result holds no email addresses, phone, card or IBAN numbers, or US Social Security numbers. The caller's own document ID isn't checked, as long as it matches the input. | Fail |
| `known-vocabulary` | Types and tags come from the Frame, type tags appear only with their own type, a result in review has no type and at least one reason, and a review route is one the caller configured, on a result in review | Fail |
| `review-is-visible` | A result in review is reported as a warning | Fail |
| `calibrated-answers` | The answers came from a calibrated System One model, not an LLM | Warn |

A failed Guard holds the result back and sends the document to a person. It
never repairs the result.

**Live results are checked by `ask-guarded` (#20).** Live decisions go through
`pixi run ask-guarded`, the Cog's default interface (`decide-guarded`). It
asks the model through `ask-composed`, then runs the output Guards on the
result:

- every Guard passes: the result is returned as it came;
- a Guard warns: the result is returned, with the warning in its problems;
- a Guard fails: the result is held back. The call returns a failed envelope
  with the error code `guard-failed` and no payload, so nothing the Guards
  caught reaches the caller, and its problems name the Guards that failed.

The Op layer can't run Guards itself, so the check has to live in the Cog's
own entry point. `ask-composed` (the `decide` interface) stays declared and
unchecked, because Workbench activates a provider only for a Cog that has
one. Workbench also activates an Op's steps only when they run
`ask-composed`, so an Op that runs `ask-guarded` needs this Cog activated
directly first, with `activate-composition`. Anything that calls
`ask-composed` directly must run `guards/result_guard.py` on each result
before using it. CI runs the Guards on the sample result for every push, and
every benchmark run checks every document.

## Unsupported work

- **No content fields.** The Cog doesn't extract invoice numbers, amounts,
  dates, party names or any other field from the document (decision 3). That
  needs a model that writes text, and it's left to the specialised Cogs
  downstream. The decision reports only facts about the file, in `file`.
- **No actions outside its own result.** The Cog is read-only. It never sends
  a message or modifies the source document or any other data. The manifest
  declares this in `prohibits` (`send_external_message`,
  `modify_source_data`). Today the prohibition is structural, because the Cog
  has no tools that could do these things.
- **No decisions that need a person.** It doesn't approve, pay or reject a
  document, and it doesn't deliver one to a reviewer. It sets `needs_review`
  and names the caller's queue, if routes were given, and the workflow and a
  person decide what happens next.
- **No more than one type.** A file holding several documents is classified
  by its main one and tagged `multiple_documents`. If no document is clearly
  the main one, it goes to review with the `no-main-document` flag. That
  includes two unrelated documents of the same type, such as two invoices:
  sending them to review is on purpose, the safe side.
- **No new types or tags.** Only the Frame's six types and 16 tags are used.
- **No inferences about people.** It doesn't infer age, gender, ethnicity,
  religion, health, disability or any other protected characteristic.
- **No other formats, and no long scans in full.** It reads plain text,
  markdown, PDF, PNG, JPEG and DOCX; a PDF page with almost no text layer is
  read with OCR, so scanned PDFs work. Old Word `.doc` files,
  password-protected PDFs and other formats are refused. OCR reads at most 10
  pages, within 150 seconds; the rest is left unread, with a `text-trimmed`
  warning. OCR uses English character models, so accented letters in scans of
  other languages can come out wrong.

## Who answers

The manifest requires the `system-one/decisions` capability and names no
default satisfier. A host admits one of:

- **cog-typesafe** — TypeSafe's Jev, a System One model trained for calibrated
  decisions (`answer_source: system-one-model`); cloud locality, TypeSafe API key.
- **cog-system-one-adapter** — TypeSafe's MIT-licensed System One adapter
  asking an admitted OpenAI-compatible model (for example local cog-qwen) for
  the same typed answers (`answer_source: llm-adapter`). Same shape, not the
  same meaning: LLM-stated probabilities are not calibrated decisions.

Every payload records `answered_by.model` and `answered_by.answer_source`, and
the envelope binding carries the host's full composition provenance.

`decide` isn't told which model answered, so the same thresholds apply to
every provider for now. Treat answers from the adapter as weaker evidence.
The `calibrated-answers` Guard warns when an LLM answered. We use local Qwen
through the adapter (decision 2). Its confidence is almost always 1.0 or 0.0,
so tuning the thresholds doesn't help with it (#8); the review rules that work
are the ones that check answers against each other or count words. It also
needs the adapter to enforce the answer format and Qwen's thinking turned on,
which the suite doesn't offer yet: see
[Running local Qwen](docs/suite-notes.md#running-local-qwen). While we use
Qwen, every live result carries the `calibrated-answers` warning. That's
expected, not a fault.

## Using it

```bash
pixi install
pixi run check                                            # self-check, model-free
pixi run prepare -- --bundle examples/sample-bundle.json  # the turn, no call
pixi run replay -- --bundle examples/sample-bundle.json --result examples/sample-result.json
pixi run export-fixtures -- --run /path/to/run --step STEP_ID --name thresholds  # STEP_ID: the Op step that ran this Cog
pixi run test                                             # model-free suite
```

Live decisions: admit a System One binding in Workbench, then from
cog-workbench run
`pixi run suite -- activate-composition --context cog-document-classification --binding-id ID --revision N`,
and here `pixi run ask-guarded -- --request bundle.json`, which runs the
output Guards on the result (`ask-composed` gives the unchecked result).

`examples/sample-result.json` is an illustrative fixture (model
`illustrative-fixture`), not a recorded model response. The tests use it to
exercise the decision policy.

After editing `context/questions.json`, run `pixi run derive-schema` so
`$defs.answers` in the output schema matches the questions; `check` refuses
drift. Results are **envelope v1** (see cog-smith/ENVELOPE.md); `ok: true`
may carry problems, and a Gate decides. How a workflow should read and route
the result is in [docs/integration.md](docs/integration.md).

## Where the machinery came from

`src/cog_core.py`, `src/cog_cli.py` and `src/system_one_contract.py` are
shared cog-smith decision-cog machinery — do not edit them here; `smith check`
verifies the copies. `scripts/composed_usage.py` is Workbench's canonical
composed-usage adapter. This Cog's identity lives in its manifest
(`pixi.toml`), `context/`, and `src/task_logic.py`.
