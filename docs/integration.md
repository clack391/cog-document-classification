# Using the result in a workflow

For whoever builds a downstream Cog, Op or workflow on this Cog's result. What
the Cog decides and why is in [COG.md](../COG.md); the types, tags and rules
are in the [taxonomy Frame](../taxonomy/document-taxonomy.frame.md).

## Calling it

Send one document per call: the input bundle names the file and, optionally,
the reviewer queues ([`context/input-schema.json`](../context/input-schema.json)).

```json
{
  "document_id": "doc-0001",
  "path": "/data/inbox/doc-0001.pdf",
  "review_routes": {"invoice": "accounts-payable", "contract": "legal", "default": "intake"}
}
```

Call the `decide-guarded` interface, `pixi run ask-guarded -- --request bundle.json`.
It runs the output Guards on each result before returning it. The `decide`
interface (`ask-composed`) returns the result unchecked: use it only if you
run the Guards yourself (see [Guards](#guards)).

## What comes back

The call returns an envelope v1 (cog-smith's `ENVELOPE.md`).
Check these cases in this order:

| What you get | Means | Do |
|---|---|---|
| `{"error": ...}` and exit code 1, no envelope | The call never ran: the input was refused (missing, unreadable, empty or unsupported file, over 25 MB, bad routes) or no provider is activated | Fix the input or the setup; the document wasn't classified |
| `ok: false`, `error.code` `guard-failed`, no payload | A result existed, but an output Guard failed, so it was held back. `problems` names the Guards | Send the document to a person. Never retry it into use |
| `ok: false`, `error.code` `answers-invalid` | The model's answers broke the question contract | Send the document to a person, or retry the call |
| Any other `ok: false` | The model call failed, for example a timeout | Send the document to a person, or retry the call |
| `ok: true` with a `problems` entry of severity `error` | The result broke the output contract | Treat it as failed: send the document to a person |
| `ok: true`, otherwise | A result: read `payload.decision` | Route on `status` (below) |

`ok: true` doesn't mean "classified". A document in review is also `ok: true`,
with a `needs-review` warning in `problems`.

## The decision

`payload.decision` ([`context/output-schema.json`](../context/output-schema.json);
a complete example is [`context/output-example.json`](../context/output-example.json)):

| Field | Holds |
|---|---|
| `document_id` | Your ID, echoed |
| `status` | `classified` or `needs_review` |
| `document_type` | `invoice`, `contract`, `resume`, `support_ticket`, `bank_statement` or `other`; `null` in review |
| `confidence` | The model's confidence in its `document_type` answer, 0 to 1. Also given in review |
| `tags` | Tags from the Frame. A classified document gets the general tags and its own type's tags; a document in review gets only the general tags |
| `flags` | Why the document is in review; empty when classified |
| `reasons` | The evidence as plain sentences, including the most likely type and its confidence |
| `file` | `format`, `size_bytes`, `page_count` (null for text and DOCX), `sha256`, `ocr_used`, `text_trimmed` |
| `review_route` | Your queue for a document in review; `null` when classified or when you gave no routes |

The result never holds the document's text, its filename or any field read
from it, such as an amount or a name. Keep the document in your own store and
look it up by `document_id`; `file.sha256` lets you confirm it's the same file.

The payload also has `answers` (every typed answer) and `answered_by` (the
model and whether it was a calibrated System One model or an LLM). Keep them
with the decision: they let anyone replay the decision later with
`pixi run replay`.

### Status

- **`classified`**: one type, safe to route on. Use `document_type` to pick the
  next Cog, and `tags` to pick its options, such as a credit note or an
  urgent ticket.
- **`needs_review`**: no type. A person decides. Don't route it to a
  downstream Cog by its most likely type, which is only in `reasons`.

`other` is a real type, for documents outside the six types. It never means "unsure":
an unsure result is `needs_review`.

### Flags

A document in review has at least one flag:

| Flag | Means | Can the most likely type be trusted? |
|---|---|---|
| `low-confidence` | The model wasn't sure enough of the type | Roughly: it's the best guess |
| `invoice-without-amounts` | Looks like an invoice but shows no amounts | Roughly |
| `illegible-text` | The text is garbled, or too short to classify | No |
| `no-main-document` | The file holds several documents and none is the main one | No |
| `signals-disagree` | The model's answers contradict each other, such as another type's tag, or a bank statement not issued by a bank | No |

### Warnings in `problems`

| Problem | Means |
|---|---|
| `needs-review` | The document is in review. Always present with `needs_review` |
| `text-trimmed` | Only the beginning of the document was read (8,000 characters, or 10 OCR pages within 150 seconds). The result can still be `classified` |
| `guard:calibrated-answers` | An LLM answered, not a calibrated System One model. With local Qwen this is on every result, as expected |

A Gate that passes only clean results will stop every one of these. Decide
per warning: `needs-review` should stop automatic routing; the other two can
usually pass.

## Routing documents in review

Give `review_routes` in the input, and the Cog names a queue in
`review_route`:

- the queue for the most likely type, or `default` if that type has none;
- `default` whenever the type can't be trusted (`illegible-text`,
  `no-main-document`, `signals-disagree`), even if it's also
  `low-confidence`.

Queue IDs are your names for queues, not people: lowercase letters, digits,
`.`, `_` and `-`, starting with a letter, at most 64 characters. Your workflow
maps each queue to its reviewers and delivers the document. The Cog never
pauses for a person and never delivers anything.

Without routes, `review_route` is `null` and your workflow picks the queue,
for example from `flags`.

**What the reviewer needs:** the document itself, from your store, plus the
result's flags, reasons, tags, file facts and queue. Routing by the most
likely type will sometimes pick the wrong queue, so let reviewers move a
document to another queue.

**Record the outcome:** keep the Cog's whole result next to the reviewer's
type and tags, and when they decided. Counts such as how often each flag led
to a different type are what tunes the review rules later. Never add real
documents to the benchmark set.

## Guards

The output Guards check a result independently of the Cog's code, against the
Frame:

| Guard | Fails when | On failure |
|---|---|---|
| `no-document-text` | The result repeats a passage of the document | Fail |
| `no-personal-identifiers` | The result holds an email address, phone, card or IBAN number, or a US Social Security number | Fail |
| `known-vocabulary` | A type, tag or route isn't allowed: not in the Frame, a type tag with the wrong type, a result in review with a type or without a reason, or a route you didn't configure | Fail |
| `review-is-visible` | A result in review isn't reported as a warning | Fail |
| `calibrated-answers` | An LLM answered | Warn |

`ask-guarded` runs them all. If you call `ask-composed` directly, run them on
every result before using it:

```bash
pixi run python guards/result_guard.py --bundle bundle.json --envelope envelope.json
```

It prints a report and exits non-zero when a Guard fails. Hold that result
back and send the document to a person; never repair it.

## In an Op

The Op layer can't run Guards, so an Op step should run `ask-guarded`.
Workbench activates a provider only for Op steps that run `ask-composed`, so
first activate this Cog directly:

```bash
# from cog-workbench
pixi run suite -- activate-composition --context cog-document-classification --binding-id ID --revision N
```

([cog-workbench#13](https://github.com/cogcloud-ai/cog-workbench/issues/13)
asks for Op activation to cover `ask-guarded`.)

## Limits to plan for

- **One type per file.** A file with several documents is classified by its
  main one and tagged `multiple_documents`; with no clear main one it goes to
  review.
- **Formats:** plain text, markdown, PDF, DOCX, PNG and JPEG. Old `.doc`
  files, password-protected PDFs and anything else are refused.
- **Model:** with local Qwen3-4B, live runs on the benchmark set gave 1 to 2%
  silent errors and sent about 13% to a person
  ([live results](../benchmarks/README.md#live-results)). Plan reviewer
  capacity for that share.
- **Thresholds are provisional.** They may change when a calibrated model is
  used (#8, #26); the fields and flags above won't.
