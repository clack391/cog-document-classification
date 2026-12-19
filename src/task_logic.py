"""Document Classification task logic: the only file in src/ this Cog owns.

A System One model answers the typed questions in context/questions.json about
one document's text: which of six types it is, whether the text is legible,
who issued it, and one yes/no question per tag. This code turns those answers
into the classification, applying the policy in
taxonomy/document-taxonomy.frame.md:

- the type is the model's `document_type` choice when its confidence is at
  least MIN_TYPE_CONFIDENCE;
- low confidence, illegible or too little text, or contradicting answers send
  the document to review instead; a document in review gets no type, and every
  reason is stated;
- tags apply at TAG_THRESHOLD, and a type's own tags are reported only with
  that type;
- when the caller gives review routes, a document in review names the queue
  for its most likely type, or `default` when that type can't be trusted.

The input names the document's file by `path` (decision 4); extraction.py
reads it, and the decision reports facts about the file (decision 3). The
thresholds are placeholders until the benchmark sets tune them.
"""
import re

# Placeholder thresholds (taxonomy/README.md). decide() is not told which model
# answered, so one set of thresholds applies to every provider for now.
MIN_TYPE_CONFIDENCE = 0.85
TAG_THRESHOLD = 0.7
MIN_LEGIBLE = 0.5
MIN_MAIN_DOCUMENT = 0.5    # below this, no document in the text is clearly the main one
CONTRADICTION = 0.9         # a type tag this strong for another type contradicts the type
INVOICE_MIN_AMOUNTS = 0.3   # an invoice whose amounts answer is below this is suspect
MIN_WORDS = 20              # fewer words than this is too little text to classify

# Flags that make the most likely type untrustworthy, so routing by it would
# be a guess: these documents go to the caller's `default` queue (#5).
UNTRUSTED_TYPE_FLAGS = ("illegible-text", "signals-disagree", "no-main-document")

# Only these issue a bank statement (Frame: a bank, card issuer or payment provider).
BANK_ISSUER = "bank_or_card_issuer"
# Chinese and Japanese script, where each character counts as a word, since
# those languages don't put spaces between words. Korean does, so it doesn't.
CJ = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")

TAG_PREFIX = "tag_"
GENERAL_TAGS = ("contains_personal_data", "contains_financial_amounts", "time_sensitive",
                "signed", "draft_or_template", "multiple_documents", "non_english")
TYPE_TAGS = {
    "invoice": ("invoice_reminder", "invoice_credit_note"),
    "contract": ("contract_nda", "contract_employment", "contract_amendment"),
    "resume": (),
    "support_ticket": ("ticket_urgent", "ticket_complaint", "ticket_billing", "ticket_bug_report"),
    "bank_statement": (),
    "other": (),
}


def check_input(bundle):
    """Input checks beyond the input schema. An `error` refuses the run; a
    `warning` lets it continue."""
    import cog_core
    import extraction
    if not isinstance(bundle.get("path"), str):
        return []   # the input schema already reports it
    try:
        document = extraction.read(bundle["path"])
    except extraction.DocumentError as exc:
        return [cog_core.problem("input", exc)]
    problems = []
    if not document["text"].strip():
        problems.append(cog_core.problem("input", "no text could be read from the document"))
    elif document["trimmed"]:
        why = {extraction.TOO_LONG: f"its text is longer than {extraction.MAX_TEXT_CHARS:,} characters",
               extraction.OCR_PAGES: f"OCR reads at most {extraction.MAX_OCR_PAGES} scanned pages",
               extraction.OCR_TIME: f"OCR stopped after {extraction.OCR_BUDGET_S} seconds"}
        problems.append(cog_core.problem(
            "text-trimmed", f"only the beginning of the document was classified: {why[document['trim_reason']]}",
            "warning"))
    return problems


def _text(bundle):
    """The document's text as the model sees it: read from `path`, trimmed."""
    import extraction
    return extraction.read(bundle["path"])["text"]


def state(bundle):
    """Only the document's text, trimmed to fit the model. The caller's ID and
    the path stay here: the filename is never sent to the model (Frame: Inputs)."""
    return {"text": _text(bundle)}


def file_facts(bundle):
    """Decision 3's metadata: facts about the file and how its text was read,
    never its content or its name."""
    import extraction
    document = extraction.read(bundle["path"])
    return {"format": document["format"], "size_bytes": document["size"],
            "page_count": document["page_count"], "sha256": document["sha256"],
            "ocr_used": document["ocr_used"], "text_trimmed": document["trimmed"]}


def questions(bundle, declared):
    return declared


def _probability(answers, tag):
    return answers[TAG_PREFIX + tag]["noul"]


def word_count(text):
    """Words in the text: pieces between spaces that hold a letter, so numbers
    don't count, plus each Chinese or Japanese character. A piece counts whole,
    so the vowel signs of Indic scripts don't split a word."""
    pieces = CJ.sub(" ", text).split()
    return sum(any(ch.isalpha() for ch in piece) for piece in pieces) + len(CJ.findall(text))


def review_route(bundle, top, flags):
    """The caller's queue for a document in review: the one for its most
    likely type, or `default` when that type has no queue or can't be
    trusted. None when the document is classified or no routes were given."""
    routes = bundle.get("review_routes")
    if not flags or not routes:
        return None
    if any(flag in UNTRUSTED_TYPE_FLAGS for flag in flags):
        return routes["default"]
    return routes.get(top, routes["default"])


def decide(bundle, answers):
    answer = answers["document_type"]
    top, confidence = answer["choice"], answer["confidence"]
    flags, reasons = [], []

    if confidence < MIN_TYPE_CONFIDENCE:
        flags.append("low-confidence")
        reasons.append(f"type confidence {confidence:.2f} is below {MIN_TYPE_CONFIDENCE} (top type: {top})")
    legible = answers["text_legible"]["noul"]
    if legible < MIN_LEGIBLE:
        flags.append("illegible-text")
        reasons.append(f"text legibility {legible:.2f} is below {MIN_LEGIBLE}")
    main = answers["main_document_clear"]["noul"]
    if main < MIN_MAIN_DOCUMENT:
        flags.append("no-main-document")
        reasons.append(f"main-document clarity {main:.2f} is below {MIN_MAIN_DOCUMENT}: no document is clearly the main one")
    words = word_count(_text(bundle))
    if words < MIN_WORDS:
        if "illegible-text" not in flags:
            flags.append("illegible-text")
        reasons.append(f"the text has {words} words, fewer than {MIN_WORDS}: too little to classify")
    issuer = answers["issuer"]["choice"]
    if top == "bank_statement" and issuer != BANK_ISSUER:
        flags.append("signals-disagree")
        reasons.append(f"the top type is bank_statement but the issuer is {issuer}")
    for other_type, tags in TYPE_TAGS.items():
        for tag in tags if other_type != top else ():
            if _probability(answers, tag) >= CONTRADICTION:
                if "signals-disagree" not in flags:
                    flags.append("signals-disagree")
                reasons.append(f"{tag} is {_probability(answers, tag):.2f} but the top type is {top}")
    amounts = _probability(answers, "contains_financial_amounts")
    if top == "invoice" and amounts < INVOICE_MIN_AMOUNTS:
        flags.append("invoice-without-amounts")
        reasons.append(f"top type is invoice but contains_financial_amounts is {amounts:.2f}")

    review = bool(flags)
    candidates = GENERAL_TAGS if review else GENERAL_TAGS + TYPE_TAGS[top]
    if not review:
        reasons.insert(0, f"document_type {top} (confidence {confidence:.2f})")
    return {"document_id": bundle["document_id"],
            "status": "needs_review" if review else "classified",
            "document_type": None if review else top,
            "confidence": confidence,
            "tags": [tag for tag in candidates if _probability(answers, tag) >= TAG_THRESHOLD],
            "flags": flags,
            "reasons": reasons,
            "review_route": review_route(bundle, top, flags),
            "file": file_facts(bundle)}


def check_output(payload, bundle):
    """Contract checks, reported in `problems`. A document in review is also
    reported as a warning, so an Op's Gate passes it with problems rather than
    as clean."""
    import cog_core
    problems = []
    decision = payload["decision"]
    if decision["document_id"] != bundle["document_id"]:
        problems.append(cog_core.problem("consistency", "decision names a different document"))
    if decision["status"] == "classified" and decision["document_type"] is None:
        problems.append(cog_core.problem("consistency", "a classified document needs a type"))
    if decision["status"] == "needs_review":
        if decision["document_type"] is not None:
            problems.append(cog_core.problem("consistency", "a document in review must not get a type"))
        if not decision["flags"] or not decision["reasons"]:
            problems.append(cog_core.problem("consistency", "review needs a flag and a stated reason"))
        else:
            problems.append(cog_core.problem(
                "needs-review", "document needs review: " + "; ".join(decision["reasons"]), "warning"))
    route, routes = decision.get("review_route"), bundle.get("review_routes")
    if route is not None and decision["status"] != "needs_review":
        problems.append(cog_core.problem("consistency", "only a document in review gets a review route"))
    if route is not None and route not in (routes or {}).values():
        problems.append(cog_core.problem("consistency", "the review route is not one of the caller's queues"))
    if route is None and routes and decision["status"] == "needs_review":
        problems.append(cog_core.problem("consistency", "review routes were given, but the document in review has none"))
    return problems
