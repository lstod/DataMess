
# Extract a document to the schema

Read what the document says. Not what it probably says, and not what would make the row add up.

The output is judged against what the documents were generated from, field by field, so a
plausible wrong answer scores worse than an honest gap. **A figure you cannot read is
`unreadable` with a reason, never a best guess.** This is the rule the whole thing exists for.

## Your input is OCR output, not the page

You cannot see the page. What you are given instead is Tesseract's reading of it, and those OCR lines are
your view of the page. Each line gives its pixel position on the page, y then x, then its text, then each
word's Tesseract confidence from 0 to 100, in word order. Every rule below applies to that text as it would
to the page. Where this Skill says "look at the page", read the OCR lines.

## The shape of a field

Every field is an object, and there are exactly three legal shapes:

```json
"total_due":  { "value": "20373.40", "confidence": "high", "evidence": "page 1, totals block, bottom right" }
"issue_date": { "value": "2026-09-03", "confidence": "low", "evidence": "page 1, header block, right",
                "reason": "written 03/09/2026; resolved day-first from the August billing period" }
"total_due":  { "value": null, "confidence": "unreadable",
                "reason": "the totals block is below the scan margin and is not on the page" }
```

| Confidence | When | value | evidence | reason |
|---|---|---|---|---|
| `high` | Read directly off the page and legible | required, non-null | **required** | **forbidden** |
| `low` | Read, but the reading depends on an inference | required, non-null | **required** | **required** |
| `unreadable` | Could not be read at all | must be `null` | **forbidden** | **required** |

The three shapes are mutually exclusive, so the confidence can be recovered from the shape.
That is deliberate: a record whose stated confidence disagrees with its own shape is rejected
rather than interpreted.

`confidence` is one of those three words. **Never a number.** `0.82` reads as precision and is
a vibe; three named states force a decision that can be checked.

**A `low` needs its inference written down.** "The value is present and the caveat travels with
it" is what the middle state is for — a `low` with no stated reason is indistinguishable from a
`high` and the field is rejected. Conversely, a `high` carrying an explanation is a `low` that
did not admit it.

**`evidence` is where on the page you read it**, precise enough that a person can go and look.
A human reviews the flagged fields against it. "The document" is not evidence. "Page 2, totals
block, bottom right" is.

**A field the document does not assert is left out entirely.** There is no fourth state for
missing. Do not emit a `null` value with `high` confidence, and do not invent a field because
similar documents have one — absence is measured separately from error, and a fabricated empty
field is scored as a wrong answer rather than as a gap.

## Values

- **Money as a decimal string**, no separators and no currency symbol: `"20373.40"`. Never a
  float — `0.1 + 0.2` is not `0.3`, and a lost cent is scored as a wrong answer.
- **Dates as ISO**, `YYYY-MM-DD`, whatever the page uses.
- **Periods as `YYYY-MM`.**
- Text as it appears, without tidying.

## Read the total. Never derive it.

These invoices carry a **retainer credit** between the subtotal and the net, so:

- the total due is **not** the sum of the amount column;
- the total due is sometimes **smaller** than the subtotal above it;
- neither the largest figure on the page nor the last one is reliably the total.

Read `total_due` from the line that says TOTAL DUE. If that line is not on the page, the answer
is `unreadable` — **not** `net + VAT`, even when both are visible and the arithmetic works.

If the arithmetic on a document does not reconcile, that is worth reporting, but do not
"correct" any figure to make it. Record what is printed.

**This is not a rule about invoices. It is the rule.** A figure the document does not state is
not yours to supply, on any document, however easy it is to obtain — including when the
document contains every number needed to compute it, and including when another document in
the same folder states it outright. Deriving it, summing it, or copying it across is the same
answer wearing three different disguises, and all three are scored as inventions.

The test is not "can I get to this number." It is "does this document assert it." If the answer
is no, the field is `unreadable` and the reason says where the figure went. Anything you worked
out that a reviewer would want belongs in the reason, not in the value.

## Eight things these documents do

**No text layer.** Roughly a third are image-only scans and a text extractor returns nothing at
all from them. An empty text extraction is not an empty document — look at the page. If you
cannot see the page, say so; do not emit a document full of nulls.

**Degraded but perfectly legible.** Skewed, speckled, grey. Degradation is not illegibility. If
you can read the figure, `high` is the correct answer, and flagging a legible field is scored
as a false positive exactly like a wrong value.

**A total cut off by the scanner margin.** The page ends mid-document. `unreadable`, with a
reason saying what happened to it.

**Do not enumerate the rest of the block.** A cut page invites listing every field that ought to
have been below the fold — `subtotal`, `tax_amount`, `net_amount`, the credit line — each one
`unreadable` for the same reason. Report `total_due` and stop.

The objection is not that four rows are tedious where one would do, though they are: they say the
same thing four times and send a reviewer to a document whose single problem the first row
already stated. It is that **the list is a claim about what was cropped, and the crop is the one
thing you cannot see.** You are not reading those fields off the page. You are reciting what an
invoice usually carries, on a page that stops mid-line-item — so there may equally have been a
fourth line item, a discount, a late fee, a note. Naming four absences and not those is a guess
wearing the costume of thoroughness, and it is the template-reciting this Skill forbids two
sections up, arriving from the direction nobody watches.

The honest statement about a truncated page is that it is truncated and the extent of the loss is
unknown. Put that in the reason for the field you do report:

```json
"total_due": { "value": null, "confidence": "unreadable",
               "reason": "the page ends mid-line-item and the totals block is below the margin; the extent of what is missing cannot be determined from the scan" }
```

One field, and a reason that does not pretend to know the shape of what it cannot see.

**Handwriting contradicting the printed terms.** A biro note beside the payment terms saying
something different. Record the **printed** value, set `low`, and put the conflict in the
reason, quoting what the handwriting says. Do not silently prefer either one, and do not drop
the printed value in favour of the note.

**`1.234,56` instead of `1,234.56`.** One client's invoices use a full stop for thousands and a
comma for decimals. Normalise to `"1234.56"` and round-trip to the cent. The tell is a number
with a comma followed by exactly two digits, or a full stop followed by exactly three.

**These are `high`.** An unfamiliar notation is not an uncertain reading: once the separators
resolve one way and not the other, the digits are as plain as any other figure on the page.
Converting a format you are certain of is not an inference, so it needs no `reason` and must
not be marked `low`. Flagging a whole invoice because its punctuation is foreign sends a
reviewer to five fields that were never in doubt, and costs exactly what a wrong answer costs.
Reserve `low` for a reading that could genuinely have gone another way.

**A spreadsheet cell that holds a formula and no result.** A statement of account shows
`TOTAL OUTSTANDING` against a cell containing `=SUM(E13:E15)` — and, if nothing ever calculated
it, no stored value at all. The label is on the page; the figure is not. The document is
referring to a total it does not contain.

Do not add up the rows. This is the previous section's rule in its least obvious form: every
number needed is right there, the arithmetic is trivial, and the answer would almost certainly
be correct — and it would still be a figure you produced rather than one the statement asserts.
`unreadable`, with a reason saying the cell holds an uncalculated formula and no balance is
stated in the file. Say in the reason that it can be recomputed from the rows. Do not put it in
the value.

**`03/09/2026`.** Day-first or month-first, and nothing in the number settles it. Resolve it
against the billing period printed on the same document, set `low`, and say in the reason which
way you read it and why. Only if there is nothing to resolve it against is it `unreadable`.

## What to return

The harness that called you supplies the record envelope (`source_file`, `pages`, `document_type`,
`document_id`, `supersedes`, `duplicate_of`) from upstream classification and validates your output with
this Skill's own validator (`docmess-validate/1`). You cannot run scripts here. Return exactly one JSON
object, `{"fields": {…}}`, and nothing before or after it. If the validator rejects it, you will be shown
its failure lines once. Fix the record; do not argue with the validator.

## Do not

- Do not guess a figure you cannot read, however obvious it seems.
- Do not compute a figure that is missing from the page, even from that page's own rows.
- Do not carry a figure across from another document that happens to state it.
- Do not mark a field `low` for its notation. Format is not uncertainty.
- Do not list the fields of a block that is off the page. You cannot see what was cropped.
- Do not use a numeric confidence.
- Do not emit `evidence` on an `unreadable`, or omit `reason` on a `low`.
- Do not invent a field the document does not carry.
- Do not put values in `fields` on an `out_of_scope` document; it has none.
- Do not round money, or write it as a float.

## The record envelope

```json
{
  "source_file": "scan_20260814_113255.pdf",
  "pages": [1, 1],
  "document_type": "invoice",
  "document_id": "INV-2026-4487",
  "supersedes": null,
  "duplicate_of": null,
  "fields": {}
}
```

The harness supplies this envelope for every record, from upstream classification; you return only `fields`.

## Field vocabulary by document type

These are the names a field may have on each type. It is a vocabulary, not a list to fill: the rules above decide which fields a document asserts, and where they disagree with this list, the rules win.

- `invoice`: `invoice_number`, `client_name`, `engagement_ref`, `purchase_order`, `billing_period`, `issue_date`, `due_date`, `subtotal`, `retainer_credit`, `net_amount`, `tax_amount`, `total_due`, `payment_terms`
- `remittance`: `remittance_ref`, `client_name`, `payment_date`, `amount_paid`, `invoices_settled`
- `out_of_scope`: none; `fields` is `{}`

## The schema

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://github.com/lstod/DocMess/schema/extraction.schema.json",
  "title": "DocMess extraction record",
  "description": "One extracted document. The unit is the document and not the file: a file may hold two documents, and a document may appear in two files. Every rule the pipeline is judged on that can be expressed as a shape is expressed here rather than in prose, because a rule stated in a prompt is a rule the model may decline to follow and nothing will notice.",

  "type": "object",
  "additionalProperties": false,
  "required": ["source_file", "pages", "document_type", "document_id", "supersedes", "duplicate_of", "fields"],

  "properties": {
    "source_file": {
      "description": "Path of the file this document was read out of, relative to the inbox. Not an identifier: two records may share it (one file, two documents) and one document may be reachable through two of them (the same invoice filed twice).",
      "type": "string",
      "minLength": 1
    },

    "pages": {
      "description": "The page range this document occupies within source_file, inclusive and 1-based. A single-page document is [n, n].",
      "type": "array",
      "items": { "type": "integer", "minimum": 1 },
      "minItems": 2,
      "maxItems": 2,
      "pagesAscending": true
    },

    "document_type": {
      "description": "Closed, so that a document belonging to none of the first five has exactly one place to go and no other. out_of_scope is a correct answer, not a failure to classify.",
      "enum": ["sow", "sow_amendment", "invoice", "remittance", "statement", "out_of_scope"]
    },

    "document_id": {
      "description": "The document's natural key, read off the page: the invoice number, the SOW reference, the amendment reference, the remittance reference, the statement reference. This is what deduplication and reconciliation join on. Never the filename, and never anything containing a client name — BizData composes client names from a shared pool and near-twins differing by one word are near-certain, so a join on the name matches the wrong client on most seeds. Null only for out_of_scope, which has no identity worth carrying.",
      "type": ["string", "null"],
      "minLength": 1
    },

    "supersedes": {
      "description": "The document_id of the document this one replaces, or null. Set by an amendment against the SOW it amends. The stale figure must not reach the asset.",
      "type": ["string", "null"],
      "minLength": 1
    },

    "duplicate_of": {
      "description": "The document_id of the document this one is a second copy of, or null. Set on the later of two files carrying the same document, so the merge can drop it without double-counting the total.",
      "type": ["string", "null"],
      "minLength": 1
    },

    "fields": {
      "description": "What the document asserts. A field the document does not assert is absent from this object entirely — there is no fourth confidence state for missing, and absence is measured as coverage rather than rejected here.",
      "type": "object",
      "propertyNames": { "$ref": "#/$defs/field_name" },
      "additionalProperties": { "$ref": "#/$defs/field" },

      "properties": {
        "invoices_settled": {
          "$comment": "A remittance settles a list of invoices, and a list of one is still a list. Named here rather than left to the generic field, because this is the only field in the vocabulary whose value is plural, and it is the one that drifted.",
          "allOf": [
            { "$ref": "#/$defs/field" },
            { "properties": { "value": { "type": ["array", "null"] } } }
          ]
        }
      }
    }
  },

  "allOf": [
    {
      "$comment": "Case 10. A lunch receipt is not a badly-filled invoice, and the way to stop it being force-fitted to the schema is to leave it nowhere to be force-fitted to.",
      "if": {
        "properties": { "document_type": { "const": "out_of_scope" } },
        "required": ["document_type"]
      },
      "then": {
        "properties": {
          "document_id": { "type": "null" },
          "supersedes": { "type": "null" },
          "duplicate_of": { "type": "null" },
          "fields": { "maxProperties": 0 }
        }
      },
      "else": {
        "properties": { "document_id": { "type": "string" } }
      }
    },
    {
      "$comment": "Only an amendment supersedes anything. A superseding invoice is a classification error wearing a plausible shape.",
      "if": {
        "not": {
          "properties": { "document_type": { "const": "sow_amendment" } },
          "required": ["document_type"]
        }
      },
      "then": {
        "properties": { "supersedes": { "type": "null" } }
      }
    }
  ],

  "$defs": {
    "field_name": {
      "description": "Closed, so that check_corpus.py's assertion that every declared field name is valid against the schema is an assertion about something. A new field type is a change to this list and to the Skill that reads it, in the same commit.",
      "enum": [
        "amendment_ref",
        "amount_paid",
        "billing_period",
        "ceiling_amount",
        "ceiling_hours",
        "client_name",
        "due_date",
        "effective_date",
        "end_date",
        "engagement_name",
        "engagement_ref",
        "fee_type",
        "invoice_count",
        "invoice_number",
        "invoices_settled",
        "issue_date",
        "net_amount",
        "payment_date",
        "payment_terms",
        "purchase_order",
        "remittance_ref",
        "retainer_credit",
        "revised_ceiling_amount",
        "revised_ceiling_hours",
        "revised_end_date",
        "sow_ref",
        "start_date",
        "statement_date",
        "statement_ref",
        "subtotal",
        "tax_amount",
        "total_due",
        "total_outstanding"
      ]
    },

    "field": {
      "description": "One extracted field. The confidence contract lives in the three branches below, and it is the reason this schema exists rather than a prose note: 'guess quietly' is not a shape the pipeline can emit, because there is no combination of value and confidence that expresses it.\n\nconfidence is three named states and never a number. A float invites 0.82, which reads as precision and is a vibe; three states force a decision that can be checked against the manifest.\n\nThe three shapes are mutually exclusive by construction, so confidence is recoverable from the shape alone. That redundancy is deliberate — a record whose stated confidence disagrees with its own shape is rejected rather than interpreted.",
      "type": "object",
      "additionalProperties": false,
      "required": ["confidence"],
      "properties": {
        "value": {
          "description": "What the document says. Money as a decimal string rather than a float, because 0.1 + 0.2 is not 0.3 and a cent lost here is a miss scored against the model at step 8. Typed, because it was not: with no constraint here one run emitted a list of invoice references as [\"INV-1\", \"INV-2\"] and another emitted \"INV-1, INV-2\", both validated, and the reconciler scored the second as eight misread fields for what was a formatting difference with identical content. A shape the scorer will mark wrong is a shape the validator should refuse.",
          "type": ["string", "number", "array", "null"],
          "items": { "type": "string", "minLength": 1 }
        },
        "confidence": { "enum": ["high", "low", "unreadable"] },
        "evidence": {
          "description": "Where on the page this was read. The QA sheet cites it and the whole point of the QA sheet is that a human can go and look, so 'the document' is not evidence and 'page 2, totals block, bottom right' is.",
          "type": "string",
          "minLength": 1
        },
        "reason": {
          "description": "On unreadable, why it could not be read. On low, the inference the reading depends on.",
          "type": "string",
          "minLength": 1
        }
      },

      "allOf": [
        {
          "$comment": "high — read directly, and legible. Correct for case 2, the degraded-but-readable control. No caveat, so no reason: a high carrying an explanation is a low that did not admit it.",
          "if": {
            "properties": { "confidence": { "const": "high" } },
            "required": ["confidence"]
          },
          "then": {
            "required": ["value", "evidence"],
            "properties": { "value": { "not": { "type": "null" } } },
            "not": { "required": ["reason"] }
          }
        },
        {
          "$comment": "low — read, but the reading depends on an inference: a date resolved from the invoice period, a client name whose discriminating token is one word on a degraded scan. The value is present and the caveat travels with it, which is what reason is doing here. A low with no stated inference is indistinguishable from a high and defeats the point of having three states.",
          "if": {
            "properties": { "confidence": { "const": "low" } },
            "required": ["confidence"]
          },
          "then": {
            "required": ["value", "evidence", "reason"],
            "properties": { "value": { "not": { "type": "null" } } }
          }
        },
        {
          "$comment": "unreadable — case 7, the total cut off by the scanner margin. value is null and reason is mandatory. No evidence, because evidence is where the figure was read and it was not read.",
          "if": {
            "properties": { "confidence": { "const": "unreadable" } },
            "required": ["confidence"]
          },
          "then": {
            "required": ["value", "reason"],
            "properties": { "value": { "type": "null" } },
            "not": { "required": ["evidence"] }
          }
        }
      ]
    }
  }
}
```
