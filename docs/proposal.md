**Project Proposal & Execution Blueprint: Document Classification Cog (v2 draft)**

**Lead Contributors:** Precious & Francis
**Stakeholders:** Trent & Inessa
**Built on:** the cogcloud-ai Cog / Op Builder suite, as a decision Cog (cog-smith's `decision` class)
**Repository:** https://github.com/clack391/cog-document-classification
**Target Output:** A portable, read-only Cog. It identifies a document's type, assigns tags from a fixed vocabulary and reports the model's confidence. It flags uncertain or unreadable documents for review.

Items marked **[TBD: decision N]** depend on the open decisions in section 5.

**1. Project Mission & Objective**

The Document Classification Cog serves as the "front door" for incoming documents. Before specialized Cogs can process an invoice, route a ticket, or evaluate a candidate, the system must first establish what the document is.

* **Primary Function:** Take one document file and extract its text in our own code. Run OCR for scanned pages. Then ask a System One model a fixed set of typed questions about the text. Supported formats are PDF (with a text layer or scanned), PNG and JPEG images, DOCX, markdown and plain text, and only the first 8,000 characters of text are classified (decision 4). Email attachments reach the Cog as files from whatever system receives the email. From the model's answers, the Cog:
   * assigns one document type: `invoice`, `contract`, `resume` (résumé), `support_ticket`, `bank_statement` (bank or transaction history) or `other`;
   * assigns tags from a fixed vocabulary of 16 tags;
   * reports the model's confidence in the type;
   * records file and extraction metadata: file type, page count, size, sha256, whether OCR was used (decision 3);
   * marks any document it cannot classify reliably as `needs_review`, with reasons.
* **How It Works:**
   * The model answers narrow questions with probabilities. The Cog's own code turns those answers into the classification and applies our thresholds.
   * The suite's local host (cog-workbench) and a model provider connect the model. The Cog never chooses its own model. The provider is local Qwen through the System One adapter (decision 2), with Jev or Kev as the fallback.
* **System Impact:**
   * The Cog is read-only: it never writes, sends or modifies anything outside its own result, and it declares these prohibitions in its manifest.
   * Downstream workflows get a classification they can route on. Each result carries the model, its answers and the confidence, and from Phase 2 the document's sha256, so anyone can audit it.

**2. Guardrails & Governance Standards**

To ensure accountability and prevent misclassification:

* **Zero-Guessing Policy:** The Cog never assigns a type it is not confident in.
   * When the confidence is below the threshold, or extraction was poor, the result is `needs_review` with stated reasons and no document type.
   * `other` is a real type for documents outside the taxonomy, not a fallback for uncertainty.
* **Confidence Policy:** The model returns a confidence with its answer about the type. The Cog compares it with a threshold in its decision code, where the policy is readable and covered by tests.
   * The starting threshold is 0.85, to be tuned on the benchmark sets.
   * This confidence is not the top probability. With six types, a confidence of 0.85 means a top-type probability of 0.875.
   * Jev's confidence is trained for calibration; a local LLM's is not.
   * Limitation: the suite does not yet tell the decision code which model answered, so one set of thresholds applies to every model for now. The taxonomy notes list the ways around this.
* **Escalation:**
   * Unclear documents are marked `needs_review` and reported as a warning in the result, so any workflow or consumer sees them. This covers a confidence below the threshold, poor or partial text extraction, too little text to classify, a file where no document is clearly the main one, and answers that contradict each other, such as a bank statement that a bank, card issuer or payment provider didn't issue.
   * Documents with no extractable text are refused with a clear input error.
   * Whoever consumes the result routes `needs_review` documents to a person. We don't ship an Op with a human approval Gate (decision 6). Who reviews is configurable: whoever deploys the Cog maps each document group to a reviewer queue, with a default (#5).
* **Accountability:** Every result records:
   * which model answered, and whether it was Jev or an LLM;
   * every typed answer;
   * the document's sha256, from Phase 2.

   So any classification can be traced and replayed.
* **Guards:** five independent checks that every result must pass. They're defined in the taxonomy Frame, with what happens when each fails:
   * no document text in the output;
   * no personal identifiers in the output;
   * only the Frame's types and tags;
   * a result in review is reported as a warning;
   * a warning when an uncalibrated LLM answered.

   A repository Guard also blocks committed secrets and real personal data. CI runs both on every push; the output Guards check a sample result. The Op layer can't run Guards, so live decisions go through `ask-guarded`, the Cog's default entry point: it runs the output Guards on each result and holds back any result a Guard fails (#20). CI runs them on a sample result, and every benchmark run checks every document.
* **Terminology:** We use the suite's terms:
   * **contract checks** are the Cog's checks of its own output;
   * **Guards** are independent checkers run by the wider system;
   * **Gates** decide whether a workflow continues.

**3. Role Breakdown & Technical Ownership**

**Precious: Lead for Taxonomy, Quality Criteria & Accountability**

* **Taxonomy Frame:** Author `document-taxonomy.frame.md` (Frame Spec v0.2), establishing category definitions, keyword associations, and tagging rules, as the human reference. Encode it in `context/questions.json`, which is what the model sees:
   * the type question's option descriptions;
   * one yes/no question per tag, up to 63 tags.

   Keyword hints go into the option descriptions.
* **Confidence Policy:** Define the thresholds, the escalation triggers, and the reasons the Cog reports. They live in `decide` in `src/task_logic.py`.
* **Escalation Protocol:** Define how `needs_review` results reach a person: who reviews them, what they see, and how their decision is recorded.
* **Quality Assurance:** Assemble benchmark sets: invoices, contracts, résumés, support tickets and other documents, plus edge cases such as scans, mixed documents and near-empty files.
   * Measure accuracy and calibration for each model, and tune the thresholds.
   * Save real model answers as replay tests, so the policy stays tested without calling a model.
* **Guards:** Define the Guards and their failure behaviour in the Frame, and keep `guards/` in step with them.
* **Stakeholder Alignment:** Lead project updates with Trent, Inessa, and the broader team, including decisions 2 and 6.

**Francis: Lead for Package Engineering, Extraction & Work Contract**

* **Specification & Contract:** Author `COG.md`, the human-readable contract, and the schemas in `context/`:
   * `input-schema.json`, the input bundle.
   * `output-schema.json`. Our fields (`document_id`, `status`, `document_type`, `confidence`, `tags`, `flags`, `reasons`, and the file and extraction metadata from decision 3) go in its `decision` section.
* **Package Manifest:** Maintain the `[tool.cog]` table in `pixi.toml`, the file Nebi publishes.
   * Include the extraction dependencies (for example pypdf, pypdfium2 and tesseract) and the declared prohibitions.
   * Commit `pixi.lock`. It pins exact versions for Linux x86-64 and Apple Silicon.
* **Extraction & Model Hookup:**
   * Build the extraction module: text, OCR, and trimming the text to the model's limits.
   * Connect the model by admitting a provider in cog-workbench (Jev through cog-typesafe, or local Qwen through cog-system-one-adapter) and activating it for the Cog. No custom harness or model binding is needed.
* **Build & Assembly:**
   * Create the Cog with cog-smith. *(Done 12 Oct 2026.)*
   * Run it offline with `prepare` and `replay`, and live with `ask-guarded`.
   * Validate throughout by running `pixi run check -- ../cog-document-classification --tests` from cog-smith.

**4. Implementation Phasing**

```
[ Phase 1: Contract & Questions ] ➔ [ Phase 2: Extraction & Provider ] ➔ [ Phase 3: Decision Policy & Review ] ➔ [ Phase 4: Benchmarks & Handoff ]
```

* **Phase 1: Setup, Contract & Questions** *(done 14 Dec 2026, when decision 4 settled the input: #2)*
   * Create the Cog with `smith new --class decision`. *(Done 12 Oct 2026.)*
   * Draft `document-taxonomy.frame.md` and encode it in `questions.json`. *(Done 12 Oct 2026: the working assumptions and 16 tags are confirmed, and the questions are in `context/questions.json`.)*
   * Write `COG.md` and the input and output schemas. *(The schemas are in place, with no metadata fields yet. Decision 3 has settled what the metadata is, and its fields arrive with extraction in Phase 2. Decision 4 settled the input on 14 Dec 2026: `document_id` and the file's `path`. `COG.md` is written, from the proposal and the taxonomy Frame.)*
   * Smith validation passes from this phase onward. *(It passes, and CI runs it on Linux and macOS for every push.)*
* **Phase 2: Extraction & Provider** *(in progress: local Qwen is connected and runs live; the extraction prototype is done in #3)*
   * Add the extraction dependencies to `pixi.toml` and commit `pixi.lock`. *(Done 14 Dec 2026: pypdf, pypdfium2, python-docx, pytesseract, tesseract and Pillow, all permissively licensed.)*
   * Build the extraction module. *(Prototype done 14 Dec 2026, in #3: `src/extraction.py` reads every decision-4 format, and the decision reports decision 3's file facts.)* Its limits:
      * up to 512 KiB of text per document, and about 8,000 tokens for local Qwen, which with thinking leaves roughly 6,000 to 8,000 characters of text (see the suite notes);
      * 240 seconds for each stage of our code.
   * Settle decision 2, then set up the provider in cog-workbench. *(Decision 2 settled 15 Oct 2026: local Qwen. Set up 19 Oct 2026 with three local changes to the suite: a GPU build of llama.cpp, the adapter enforcing the answer format, and Qwen's thinking turned on. See "Running local Qwen" in the suite notes, and #6. Reviewed 21 Dec 2026 in #26: we stay on Qwen3-4B with thinking on, rather than switching to Jev or Qwen3-8B; neither was tested on the full benchmark.)*
* **Phase 3: Decision Policy & Review** *(mostly done early: the policy, the review warning and the Guards are in place; the no-main-document rule (#19) is built, and review routing (#5) is designed and agreed; the first live runs added an issuer rule for bank statements and a minimum of 20 words, on 19 Oct)*
   * Implement the confidence policy and escalation triggers in the decision code. *(First version done 12 Oct 2026. The thresholds are placeholders until Phase 4.)*
   * Report `needs_review` as a warning, and refuse documents with no extractable text. *(Done 12 Oct 2026.)*
   * Settle decision 6, then implement the agreed review path. *(Settled 13 Oct 2026: flag and route. The `needs_review` flag and its warning are already in place. Who reviews is configurable per document group, as Trent advised on 15 Oct; the design is in #5.)*
   * Add Guards to the Frame and run them on every result. *(Defined 13 Oct 2026, after the 12 October sync. They run in CI and in benchmark runs, and on live results through `ask-guarded`, added 19 Dec 2026 in #20.)*
* **Phase 4: Benchmarks, Validation & Handoff** *(benchmark set started early)*
   * Build the benchmark set. *(Started 13 Oct 2026: 94 labeled synthetic documents covering every Frame rule and tag, plus the runner, the scorer and the targets: ≤ 2% silent errors, ≤ 15% sent to a person. Long documents, to test trimming, come with extraction.)*
   * Run the benchmark sets live, measure accuracy and calibration, and tune the thresholds. *(Started 19 Oct 2026 with local Qwen: silent errors fell from 10.6% to 1.1 to 2.1% across the changes, with about 13% sent to a person. Qwen's confidence is almost always 1.0, so the thresholds can't be tuned usefully with it. See the benchmark README's live results.)*
   * Save real answers as replay tests.
   * Run the final validation with cog-smith (`check --tests` and `card`).
   * Publish integration notes so downstream Cogs can consume the `decision` schema.

**5. Open Decisions**

1. **Which cog-smith version:** *settled 12 Oct 2026.* The suite's pins moved on 10 October to include the newer cog-smith, with input warnings and test-fixture export (decision machinery 0.1.4). We build on the suite's current pins: on 19 Dec 2026 we moved to the 19 November pins, which drop the compromised eMudhra certificate roots (CVE-2026-111943).
2. **Cloud Jev or local Qwen:** *settled 15 Oct 2026: local Qwen.* Trent has no company TypeSafe key, and a Jev key needs prepaid credit, so we chose local Qwen as a team. It's free, needs no key, and documents never leave our machines. Its confidence isn't calibrated, so the review threshold is tuned on the benchmark set (#8). The fallbacks are Jev, and Kev, an open-weight Jev-like model with Jev's API. Trent was told on 15 Oct and can still object. The first live runs (19 to 23 Oct) showed that Qwen3-4B needs its thinking turned on and the answer format enforced, and that its confidence is not calibrated, so the remaining borderline mistakes can't be caught by a threshold. Jev, trained for calibration, stays the option if quality must improve further.
3. **What "metadata" covers:** *settled 13 Oct 2026 by Precious and Francis.* File and extraction facts only: file type, page count, size, sha256, and whether OCR was used. Content fields such as invoice numbers need a model that writes text, so they're left to the specialised Cogs downstream. Shared with Trent & Inessa, who can still object.
4. **How documents arrive:** *settled 14 Dec 2026 by Francis, from Precious's proposal on #2.*
   * **A file path, not the file embedded as base64.** The suite already passes files by path, and base64 would keep a copy of every document with each run's input. The input is `document_id` and `path`; a relative path is relative to the Cog's folder. The Cog computes the file's sha256 itself, as decision 3's metadata, because the run record hashes only the input. The filename is never sent to the model or repeated in the result.
   * **Formats, detected from the content, not the extension:** PDF with a text layer, scanned PDF, PNG and JPEG (OCR), DOCX, markdown and plain text. Old Word `.doc` files are refused with an input error: no permissively licensed Python library reads them. Plain text and markdown are read now; the rest come with extraction (#3).
   * **Length:** files over 25 MB are refused. Only the first 8,000 characters of text are sent to the model, with a `text-trimmed` warning when more was cut: Qwen reads 8,192 tokens in all, and the questions and its thinking need most of them. A document's type is almost always clear from its first page. OCR reads at most the first 10 scanned pages, to stay within the 240-second limit. All three numbers are starting points, to be tuned on live runs.
5. **Tag vocabulary:** *settled 12 Oct 2026.* 16 tags, confirmed by Precious, are listed in the taxonomy Frame.
6. **What review looks like:** *settled 13 Oct 2026 by Precious and Francis.* Flag and route: the Cog marks uncertain documents `needs_review`, with reasons and a warning, and whichever workflow uses the result sends them to a person. There's no Op with a human approval Gate, which would pause for every document. Shared with Trent & Inessa, who can still object. Who reviews is configurable per document group, as Trent advised on 15 Oct; the design is in #5.

**6. What Changed from v1**

* **The `résumé` type ID:** it becomes ASCII `resume`. "Résumé" stays as the label.
* **Bank statements:** added as a sixth type, `bank_statement`, on 13 October 2026. At the 5 October sync, Francis described bank and transaction history as in scope.
* **"Compute a classification confidence score":** the Cog now reports the model's confidence and applies a threshold.
* **Confidence Guard:** it becomes the Confidence Policy, because in the suite a "Guard" is an independent checker outside the Cog. Real Guards were added separately on 13 October: they're defined in the Frame, and every result must pass them.
* **Human Approval Gate, "immediately diverted":** the Cog now sets a `needs_review` flag and reports a warning, and the consumer routes on it. The suite's human Gate pauses every run and cannot route selectively. Decision 6 settled it: no Op with a human Gate.
* **`cog.md` with the schemas inside:** it becomes `COG.md`, with the schemas in `context/*.json` and the questions in `questions.json`.
* **Harness development and model binding:** this becomes an extraction module plus provider setup. The suite's host connects the model.
* **"Pinned Nebi environment dependencies":** pinning comes from `pixi.lock`.
* **"Read-only permissions to guarantee zero operational risk":** the Cog now "never writes, sends or modifies anything". The suite does not sandbox Cogs, so "zero risk" overstated it.
* **Metadata:** it is scoped to file and extraction facts (decision 3).
* **Phasing:** creating the Cog and validating it with Smith now start in Phase 1, and the choice of model provider is a named step in Phase 2.
