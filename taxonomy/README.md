# Taxonomy

Owner: Precious.

## What's here

[`document-taxonomy.frame.md`](document-taxonomy.frame.md) is the taxonomy as a
Frame (Frame Spec v0.2): the types, boundary rules and tag vocabulary. It is the
source of truth.

The Cog uses it in four places:

| Where | What it holds |
|---|---|
| `context/questions.json` | The questions the model answers. Apart from the document text, they are all the model sees. |
| `src/task_logic.py` | The decision policy: thresholds, review, contradictions, and which tags are reported |
| `context/output-schema.json` | The types and tags a result may contain |
| `guards/result_guard.py` | The Guards section; also reads the types and tags to check each result |

`tests/test_frame_sync.py` fails whenever these disagree with the Frame on the
types or the tags. Change the Frame first, then the rest, and run `pixi run test`.

## How the Frame maps to the Cog

| In the Frame | In the Cog |
|---|---|
| Type definitions, signals and borderline cases | Option descriptions of the `document_type` question |
| Each tag in the Tag Vocabulary | One yes/no question named `tag_<tag>` |
| The rule on garbled or fragmentary text | The `text_legible` question, and `MIN_WORDS` in `decide` for text that is nearly empty |
| The rule on a file with no clear main document | The `main_document_clear` question |
| Who issues a bank statement | The `issuer` question, checked in `decide` |
| Review, contradiction and tag-reporting rules | `decide` in `src/task_logic.py` |
| "Not the filename" | `state` sends only the text |
| Review routes | `review_route` in `decide`, from the input's `review_routes`; `UNTRUSTED_TYPE_FLAGS` lists the flags that send a document to `default` |

The manifest also lists the Frame under `frames`. The suite carries that field
as metadata but does not load Frames into a decision Cog.

## Thresholds

These are placeholders until the benchmark set tunes them (#8). They are
constants at the top of `src/task_logic.py`. `benchmarks/score.py` sweeps
`MIN_TYPE_CONFIDENCE` against the targets in `benchmarks/targets.json`: at most
2% silent errors and at most 15% of documents sent to a person.

| Constant | Value | Rule |
|---|---|---|
| `MIN_TYPE_CONFIDENCE` | 0.85 | Below it, the document goes to review |
| `TAG_THRESHOLD` | 0.7 | At or above it, the tag applies |
| `MIN_LEGIBLE` | 0.5 | Below it, the document goes to review |
| `CONTRADICTION` | 0.9 | A type tag this strong for another type sends the document to review |
| `INVOICE_MIN_AMOUNTS` | 0.3 | An invoice whose amounts answer is below it goes to review |

**One set of thresholds for every model, for now.** The machinery calls
`decide(bundle, answers)` without saying which model answered, so `decide`
cannot apply a different threshold to Jev and to an LLM. The options are:
- choose the thresholds for whichever provider we deploy;
- have `check_output` add a warning for LLM-answered results;
- ask cog-smith to pass `answered_by` to `decide`.

## Decisions

- **12 Oct 2026:** all working assumptions confirmed by Precious: the
  filename, the borderline cases, the contradiction rules, and the 16-tag
  vocabulary.
- **12 Oct 2026:** type-tag questions now describe a document of their own
  type, for example "a support request about billing" rather than "about
  billing". An invoice would otherwise answer yes to the billing tag and trip
  the contradiction rule.
- **13 Oct 2026:** `bank_statement` added as a sixth type: bank and credit
  card statements and transaction-history exports. It has no type tags. The
  Frame is now v0.3.0.
- **13 Oct 2026:** Precious confirmed the bank statement boundaries: supplier
  statements of account, investment, pension and loan statements, and payslips
  are all `other`. No type tags for bank statements, and no extra review rule
  for a bank statement without amounts. The Frame is now v0.3.1, with no open
  working assumptions.
- **13 Oct 2026:** Guards section added after the 12 October sync: five
  output Guards, with what happens when each fails. `guards/result_guard.py`
  implements them, and a test checks that the Frame and the code name the same
  Guards. The Frame is now v0.4.0.
- **13 Oct 2026:** after a review, Guards no longer check the caller's own
  document identifier, which is echoed back unchanged. Date-like IDs were
  being mistaken for phone numbers. The Frame is now v0.4.1.
- **14 Oct 2026:** after Francis's review of the benchmark set, both leads
  agreed that a named person's work contact details count for
  `contains_personal_data`, just like personal ones; the Frame and the
  question now say "contact details (work or personal)". The document
  identifier is skipped only when it matches the input's, so an altered one is
  still checked. The Frame is now v0.4.2.
- **19 Oct 2026:** the Frame's rule that a file with no clear main document
  goes to review now has its own question, `main_document_clear`, and review
  rule, `MIN_MAIN_DOCUMENT` = 0.5 with the `no-main-document` flag (#19, agreed
  with Francis on 15 Oct). Before this it relied on the model being unsure of
  the type. It's the first change to the output schema's flags since COG.md.
  Two unrelated documents of the same type, such as two invoices, also go to
  review. That's on purpose, the safe side, even though the type would be
  right whichever one was picked.
- **19 Oct 2026:** from the first live runs with local Qwen (Qwen3-4B with
  thinking), two rules moved out of the question wording and into code,
  because the model read the exclusions in the option descriptions and still
  overrode them. A new `issuer` question asks who issued the document, and
  `decide` sends a `bank_statement` that a bank, card issuer or payment
  provider didn't issue to review (`signals-disagree`). That catches supplier
  statements of account and mortgage statements. Text under `MIN_WORDS` = 20
  words goes to review as `illegible-text`, whatever the model says: on the
  tune split the review cases have 2 and 11 words, and the shortest real
  document has 35. Precious chose 20 words and reusing the existing flags.
  The Frame is now v0.4.3.
- **19 Dec 2026:** review routing (#5), as Precious and Francis agreed on the
  issue in October, following Trent's advice that who reviews depends on the
  document group. The caller may give `review_routes`: a queue ID per type,
  with a required `default`. A document in review goes to the queue for its
  most likely type, or to `default` when that type has no queue or when
  `illegible-text`, `signals-disagree` or `no-main-document` makes the type
  untrustworthy. Those flags win over `low-confidence`. `invoice-without-amounts`
  keeps the invoice queue, since the type itself isn't in doubt. Queue IDs
  start with a letter and have at most 64 characters, so a phone number or
  email address pasted in as a route is refused at the input. The Frame is
  now v0.5.0.

## Validation

- **The Frame's frontmatter:** check it with `frame_validator.py` from the Frames toolkit.
- **The questions, the policy and the sync with the Frame:** `pixi run test`.
- **The content:** the [benchmark set](../benchmarks/README.md), which is step 8 of the Frame playbook. `REQUIRED_RULES` in `benchmarks/bench.py` lists the Frame's rules, and every rule needs at least one labeled document. `RULE_PHRASES` links each rule to its wording in the Frame, and a test fails when the two drift apart.
