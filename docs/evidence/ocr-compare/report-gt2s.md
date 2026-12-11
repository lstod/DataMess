# OCR comparison gt2s: the gt2 runs after the retainer credit sign check

> Published 2026-12-11, unchanged from its rendering except for this note. The disclosure below that parts B and C move flag precision doesn't describe these runs. B and C made no change on the model runs. Precision fell because part A corrected credits the model had already marked `low`, and those now score as right but over-flagged. Part C left 0 fields at `low`.

Rendered from `report-gt2s.json` (`docmess-ocr-compare-gt2s/1`) by `scripts/compare_gt2s.py`. The rules (`RULES_SIGN`, sha256 `3f68cb12581f9dd66bc2b4a563bb03a55ba9a194553e27d9cdc3d85c3eeb9cbc`) were tagged `sign-check-prereg` (`432c2a42693667ea106c583eb8fdff6e7b328178`) before any gt2s file existed. Scoring is gt2's: `1845b1263427f19ce6610477a1f3b60259053785449d63cbd4f54e96f4297340`. Intervals are Wilson 95%.

## The rule

- **A.** subtotal (s) and net_amount (n) have values and s - |c| == n exactly: if c > 0 the value becomes format(-abs(c), "f"); confidence, evidence and reason unchanged. If c <= 0 nothing changes.
- **B.** s and n have values, s - |c| != n and s + |c| != n (any sign of c, zero included): value unchanged, confidence low, the B note set as reason or appended after one space; evidence kept.
- **C.** s or n lacks a value and c > 0: value unchanged, confidence low, the C note set as reason or appended after one space; evidence kept.
- **none.** otherwise no change: a credit with no value, a non-invoice, a credit <= 0 with s or n missing, and a positive credit for which only s + |c| == n holds (counted as positive left unflagged).
- Has a value: a figure has a value when its field is present, its confidence is not unreadable, its value is not null, and parse(value) is a finite Decimal (not None, NaN, sNaN or Infinity).

## Disclosures

- the sign failure was known before the rule was written (gt2 report, wrong_by_field); the rule comes from the invoice's own arithmetic (check_corpus.py: subtotal + credit == net) and the document definition (the credit is printed and declared negative), not from the list of errors
- deterministic post-processing of existing outputs; no model call, so a new paid run would add only model run-to-run variance
- parts B and C add low flags, which moves flag precision; reported beside gt2
- case 7 credits are outside the rule's reach (hallucinated whatever the sign)
- the must-hold is true by construction and is not evidence
- cost and time in report-gt2s.json are gt2's; this is not a new run
- same 220 pages, same key and scorer as gt2; not blind
- Cowork does not run the check by default: SKILL.md is unchanged and the check is the opt-in validate.py --sign-check

## Predictions and the must-hold

Each prediction's and the must-hold's verdict is exactly held or failed, decided by its Test. A failed one is reported as failed. It causes no re-run, re-score, relabelling, rule change or edit to validate.py, sign_check.py or compare_gt2s.py.

- P1: held. each gt2s vision run has at most 2 retainer_credit errors.
  - Test: held iff errors[gt2s] <= 2 for vision-1 and vision-2; otherwise failed
  - Figures: `{"vision-1": {"gt2": 50, "gt2s": 0}, "vision-2": {"gt2": 42, "gt2s": 0}}`
- P2: held. each gt2s ocr-model run's retainer_credit errors fall by at least 80% from its gt2 run's.
  - Test: held iff 5 * errors[gt2s] <= errors[gt2] for ocr-model-1 and ocr-model-2; otherwise failed
  - Figures: `{"ocr-model-1": {"fall": 1.0, "gt2": 89, "gt2s": 0}, "ocr-model-2": {"fall": 1.0, "gt2": 101, "gt2s": 0}}`
- P3: held. regex is unchanged.
  - Test: held iff errors[gt2s] == errors[gt2] for ocr-regex-1; otherwise failed
  - Figures: `{"ocr-regex-1": {"gt2": 1, "gt2s": 1}}`
- Must-hold: held. no field whose value matches the key before matches it no longer after, on any of the five runs.
  - Test: held iff correct_to_wrong (changes whose value_before matches the declared key and value_after does not, by reconcile.matches) is 0 for every slot; otherwise failed
  - Basis: true by construction: only part A changes a value, only from c > 0 to -|c|, and every declared credit is negative (asserted by check_sign.py on every key); reported as such, not as a finding
  - Figures: `{"ocr-model-1": 0, "ocr-model-2": 0, "ocr-regex-1": 0, "vision-1": 0, "vision-2": 0}`

## retainer_credit errors, before and after

retainer_credit errors = wrong + hallucinated retainer_credit rows from reconcile.score over the scanned documents, folding on (compare_gt2.wrong_by_field's definition).

| Run | gt2 | gt2s | of which case 7 (gt2 / gt2s) | A | B | C | correct to wrong | correct to over-flagged | wrong to correct | positive left unflagged |
|---|---|---|---|---|---|---|---|---|---|---|
| `gt2s-vision-1` | 50 | 0 | 0 / 0 | 50 | 0 | 0 | 0 | 0 | 40 | 0 |
| `gt2s-vision-2` | 42 | 0 | 0 / 0 | 42 | 0 | 0 | 0 | 0 | 33 | 0 |
| `gt2s-ocr-model-1` | 89 | 0 | 0 / 0 | 89 | 0 | 0 | 0 | 0 | 83 | 0 |
| `gt2s-ocr-model-2` | 101 | 0 | 0 / 0 | 101 | 0 | 0 | 0 | 0 | 96 | 0 |
| `gt2s-ocr-regex-1` | 1 | 1 | 0 / 0 | 0 | 2 | 0 | 0 | 1 | 0 | 0 |

## Transitions by part

for each change, reconcile.score's outcome class for that document's retainer_credit before -> after; correct_to_over_flagged and wrong_to_correct are read from them.

- `gt2s-vision-1` A: wrong -> correct 40, wrong -> over_flagged 10
- `gt2s-vision-2` A: wrong -> correct 33, wrong -> over_flagged 9
- `gt2s-ocr-model-1` A: wrong -> correct 83, wrong -> over_flagged 6
- `gt2s-ocr-model-2` A: wrong -> correct 96, wrong -> over_flagged 5
- `gt2s-ocr-regex-1` B: correct -> over_flagged 1, wrong -> wrong 1

## gt2s against gt2, by defect case

Folding on. Each line gives gt2s, then gt2.

- `vision-1` Overall, field accuracy: 97.5% (96.8–98.1), 2215/2271; gt2 95.3% (94.4–96.1), 2175/2281
- `vision-1` Overall, coverage: 100.0% (99.8–100.0), 2298/2298; gt2 100.0% (99.8–100.0), 2298/2298
- `vision-1` Overall, flag precision: 63.0% (44.2–78.5), 17/27; gt2 100.0% (81.6–100.0), 17/17
- `vision-1` Overall, flag recall: 100.0% (83.9–100.0), 20/20; gt2 100.0% (83.9–100.0), 20/20
- `vision-1` Overall, correct of declared: 96.4% (95.5–97.1), 2215/2298; gt2 94.7% (93.7–95.5), 2175/2298
- `vision-1` Case 1, field accuracy: 97.5% (96.7–98.1), 1900/1949; gt2 95.1% (94.0–96.0), 1862/1958
- `vision-1` Case 1, coverage: 100.0% (99.8–100.0), 1958/1958; gt2 100.0% (99.8–100.0), 1958/1958
- `vision-1` Case 1, over-flag rate: 0.5% (0.2–0.9), 9/1958; gt2 0.0% (0.0–0.2), 0/1958
- `vision-1` Case 1, correct of declared: 97.0% (96.2–97.7), 1900/1958; gt2 95.1% (94.0–96.0), 1862/1958
- `vision-1` Case 2, field accuracy: 96.9% (92.3–98.8), 125/129; gt2 94.6% (89.3–97.4), 123/130
- `vision-1` Case 2, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `vision-1` Case 2, over-flag rate: 0.8% (0.1–4.2), 1/130; gt2 0.0% (0.0–2.9), 0/130
- `vision-1` Case 7, field accuracy: 100.0% (94.8–100.0), 70/70; gt2 100.0% (94.8–100.0), 70/70
- `vision-1` Case 7, coverage: 100.0% (95.4–100.0), 80/80; gt2 100.0% (95.4–100.0), 80/80
- `vision-1` Case 7, flag recall: 100.0% (72.2–100.0), 10/10; gt2 100.0% (72.2–100.0), 10/10
- `vision-1` Case 8, field accuracy: 97.6% (93.1–99.2), 120/123; gt2 97.6% (93.1–99.2), 120/123
- `vision-1` Case 8, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `vision-1` Case 8, flag recall: 100.0% (72.2–100.0), 10/10; gt2 100.0% (72.2–100.0), 10/10
- `vision-2` Overall, field accuracy: 97.7% (97.0–98.2), 2222/2274; gt2 95.9% (95.0–96.6), 2189/2283
- `vision-2` Overall, coverage: 100.0% (99.8–100.0), 2298/2298; gt2 100.0% (99.8–100.0), 2298/2298
- `vision-2` Overall, flag precision: 62.5% (42.7–78.8), 15/24; gt2 100.0% (79.6–100.0), 15/15
- `vision-2` Overall, flag recall: 100.0% (83.9–100.0), 20/20; gt2 100.0% (83.9–100.0), 20/20
- `vision-2` Overall, correct of declared: 96.7% (95.9–97.4), 2222/2298; gt2 95.3% (94.3–96.0), 2189/2298
- `vision-2` Case 1, field accuracy: 97.7% (97.0–98.3), 1905/1949; gt2 95.7% (94.7–96.5), 1874/1958
- `vision-2` Case 1, coverage: 100.0% (99.8–100.0), 1958/1958; gt2 100.0% (99.8–100.0), 1958/1958
- `vision-2` Case 1, over-flag rate: 0.5% (0.2–0.9), 9/1958; gt2 0.0% (0.0–0.2), 0/1958
- `vision-2` Case 1, correct of declared: 97.3% (96.5–97.9), 1905/1958; gt2 95.7% (94.7–96.5), 1874/1958
- `vision-2` Case 2, field accuracy: 97.7% (93.4–99.2), 127/130; gt2 96.9% (92.4–98.8), 126/130
- `vision-2` Case 2, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `vision-2` Case 2, over-flag rate: 0.0% (0.0–2.9), 0/130; gt2 0.0% (0.0–2.9), 0/130
- `vision-2` Case 7, field accuracy: 100.0% (94.8–100.0), 70/70; gt2 100.0% (94.8–100.0), 70/70
- `vision-2` Case 7, coverage: 100.0% (95.4–100.0), 80/80; gt2 100.0% (95.4–100.0), 80/80
- `vision-2` Case 7, flag recall: 100.0% (72.2–100.0), 10/10; gt2 100.0% (72.2–100.0), 10/10
- `vision-2` Case 8, field accuracy: 96.0% (91.0–98.3), 120/125; gt2 95.2% (89.9–97.8), 119/125
- `vision-2` Case 8, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `vision-2` Case 8, flag recall: 100.0% (72.2–100.0), 10/10; gt2 100.0% (72.2–100.0), 10/10
- `ocr-model-1` Overall, field accuracy: 99.4% (99.0–99.7), 2202/2215; gt2 95.4% (94.5–96.2), 2119/2221
- `ocr-model-1` Overall, coverage: 99.7% (99.4–99.9), 2292/2298; gt2 99.7% (99.4–99.9), 2292/2298
- `ocr-model-1` Overall, flag precision: 24.7% (16.4–35.4), 19/77; gt2 26.8% (17.8–38.0), 19/71
- `ocr-model-1` Overall, flag recall: 100.0% (83.9–100.0), 20/20; gt2 100.0% (83.9–100.0), 20/20
- `ocr-model-1` Overall, correct of declared: 95.8% (94.9–96.6), 2202/2298; gt2 92.2% (91.0–93.2), 2119/2298
- `ocr-model-1` Case 1, field accuracy: 99.5% (99.0–99.7), 1895/1905; gt2 95.2% (94.1–96.1), 1819/1911
- `ocr-model-1` Case 1, coverage: 99.9% (99.6–100.0), 1955/1958; gt2 99.9% (99.6–100.0), 1955/1958
- `ocr-model-1` Case 1, over-flag rate: 2.5% (1.9–3.4), 50/1958; gt2 2.2% (1.7–3.0), 44/1958
- `ocr-model-1` Case 1, correct of declared: 96.8% (95.9–97.5), 1895/1958; gt2 92.9% (91.7–94.0), 1819/1958
- `ocr-model-1` Case 2, field accuracy: 99.2% (95.6–99.9), 125/126; gt2 96.0% (91.0–98.3), 121/126
- `ocr-model-1` Case 2, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `ocr-model-1` Case 2, over-flag rate: 3.1% (1.2–7.6), 4/130; gt2 3.1% (1.2–7.6), 4/130
- `ocr-model-1` Case 7, field accuracy: 98.5% (91.9–99.7), 65/66; gt2 98.5% (91.9–99.7), 65/66
- `ocr-model-1` Case 7, coverage: 96.2% (89.5–98.7), 77/80; gt2 96.2% (89.5–98.7), 77/80
- `ocr-model-1` Case 7, flag recall: 100.0% (72.2–100.0), 10/10; gt2 100.0% (72.2–100.0), 10/10
- `ocr-model-1` Case 8, field accuracy: 99.2% (95.4–99.9), 117/118; gt2 96.6% (91.6–98.7), 114/118
- `ocr-model-1` Case 8, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `ocr-model-1` Case 8, flag recall: 100.0% (72.2–100.0), 10/10; gt2 100.0% (72.2–100.0), 10/10
- `ocr-model-2` Overall, field accuracy: 99.4% (98.9–99.6), 2203/2217; gt2 94.8% (93.8–95.7), 2107/2222
- `ocr-model-2` Overall, coverage: 99.7% (99.4–99.9), 2292/2298; gt2 99.7% (99.4–99.9), 2292/2298
- `ocr-model-2` Overall, flag precision: 25.3% (16.9–36.2), 19/75; gt2 27.1% (18.1–38.5), 19/70
- `ocr-model-2` Overall, flag recall: 100.0% (83.9–100.0), 20/20; gt2 100.0% (83.9–100.0), 20/20
- `ocr-model-2` Overall, correct of declared: 95.9% (95.0–96.6), 2203/2298; gt2 91.7% (90.5–92.8), 2107/2298
- `ocr-model-2` Case 1, field accuracy: 99.4% (99.0–99.7), 1897/1908; gt2 94.6% (93.5–95.5), 1809/1912
- `ocr-model-2` Case 1, coverage: 99.9% (99.6–100.0), 1955/1958; gt2 99.9% (99.6–100.0), 1955/1958
- `ocr-model-2` Case 1, over-flag rate: 2.4% (1.8–3.2), 47/1958; gt2 2.2% (1.6–2.9), 43/1958
- `ocr-model-2` Case 1, correct of declared: 96.9% (96.0–97.6), 1897/1958; gt2 92.4% (91.1–93.5), 1809/1958
- `ocr-model-2` Case 2, field accuracy: 99.2% (95.6–99.9), 124/125; gt2 94.4% (89.0–97.3), 119/126
- `ocr-model-2` Case 2, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `ocr-model-2` Case 2, over-flag rate: 3.9% (1.7–8.7), 5/130; gt2 3.1% (1.2–7.6), 4/130
- `ocr-model-2` Case 7, field accuracy: 98.5% (91.9–99.7), 65/66; gt2 98.5% (91.9–99.7), 65/66
- `ocr-model-2` Case 7, coverage: 96.2% (89.5–98.7), 77/80; gt2 96.2% (89.5–98.7), 77/80
- `ocr-model-2` Case 7, flag recall: 100.0% (72.2–100.0), 10/10; gt2 100.0% (72.2–100.0), 10/10
- `ocr-model-2` Case 8, field accuracy: 99.2% (95.4–99.9), 117/118; gt2 96.6% (91.6–98.7), 114/118
- `ocr-model-2` Case 8, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `ocr-model-2` Case 8, flag recall: 100.0% (72.2–100.0), 10/10; gt2 100.0% (72.2–100.0), 10/10
- `ocr-regex-1` Overall, field accuracy: 92.6% (91.4–93.6), 2088/2255; gt2 92.6% (91.4–93.6), 2089/2256
- `ocr-regex-1` Overall, coverage: 100.0% (99.8–100.0), 2298/2298; gt2 100.0% (99.8–100.0), 2298/2298
- `ocr-regex-1` Overall, flag precision: 10.8% (5.9–18.7), 10/93; gt2 10.9% (6.0–18.9), 10/92
- `ocr-regex-1` Overall, flag recall: 50.0% (29.9–70.1), 10/20; gt2 50.0% (29.9–70.1), 10/20
- `ocr-regex-1` Overall, correct of declared: 90.9% (89.6–92.0), 2088/2298; gt2 90.9% (89.7–92.0), 2089/2298
- `ocr-regex-1` Case 1, field accuracy: 92.4% (91.2–93.5), 1786/1932; gt2 92.5% (91.2–93.5), 1787/1933
- `ocr-regex-1` Case 1, coverage: 100.0% (99.8–100.0), 1958/1958; gt2 100.0% (99.8–100.0), 1958/1958
- `ocr-regex-1` Case 1, over-flag rate: 1.3% (0.9–1.9), 26/1958; gt2 1.3% (0.9–1.9), 25/1958
- `ocr-regex-1` Case 1, correct of declared: 91.2% (89.9–92.4), 1786/1958; gt2 91.3% (89.9–92.4), 1787/1958
- `ocr-regex-1` Case 2, field accuracy: 91.5% (85.5–95.2), 119/130; gt2 91.5% (85.5–95.2), 119/130
- `ocr-regex-1` Case 2, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `ocr-regex-1` Case 2, over-flag rate: 0.0% (0.0–2.9), 0/130; gt2 0.0% (0.0–2.9), 0/130
- `ocr-regex-1` Case 7, field accuracy: 100.0% (94.4–100.0), 65/65; gt2 100.0% (94.4–100.0), 65/65
- `ocr-regex-1` Case 7, coverage: 100.0% (95.4–100.0), 80/80; gt2 100.0% (95.4–100.0), 80/80
- `ocr-regex-1` Case 7, flag recall: 100.0% (72.2–100.0), 10/10; gt2 100.0% (72.2–100.0), 10/10
- `ocr-regex-1` Case 8, field accuracy: 92.2% (86.2–95.7), 118/128; gt2 92.2% (86.2–95.7), 118/128
- `ocr-regex-1` Case 8, coverage: 100.0% (97.1–100.0), 130/130; gt2 100.0% (97.1–100.0), 130/130
- `ocr-regex-1` Case 8, flag recall: 0.0% (0.0–27.8), 0/10; gt2 0.0% (0.0–27.8), 0/10

## Slot legend

compare_ocr.py's sections below name each run by its slot:

- `vision-1` is `gt2s-vision-1`
- `vision-2` is `gt2s-vision-2`
- `ocr-model-1` is `gt2s-ocr-model-1`
- `ocr-model-2` is `gt2s-ocr-model-2`
- `ocr-regex-1` is `gt2s-ocr-regex-1`

---

# OCR comparison: vision against OCR on scanned pages

Scans only, 10 test seeds (31001, 31002, 31003, 31004, 31005, 31006, 31008, 31009, 31010, 31011), 220 scanned pages. Rendered from `report.json` (`docmess-ocr-compare-gt2s/1`, set `test`) by `scripts/compare_ocr.py`; every figure below comes from that file. Intervals are Wilson 95%.

## Headline

Run 1, folding on, case 1 and overall, field accuracy and coverage. A pipeline is called better only when its interval lies strictly above the other's. Each line also carries both runs' correct of declared (the verdict's bucket) and case 1 over-flag rate. Neither is ranked; both are there so that answering "unreadable" cannot pass as accuracy.

- Case 1, field accuracy, vision-1 vs ocr-model-1: ocr-model-1 better. Correct of declared: vision-1 97.0% (96.2–97.7), 1900/1958; ocr-model-1 96.8% (95.9–97.5), 1895/1958. Case 1 over-flag rate: vision-1 0.5% (0.2–0.9), 9/1958; ocr-model-1 2.5% (1.9–3.4), 50/1958.
- Case 1, coverage, vision-1 vs ocr-model-1: not separated. Correct of declared: vision-1 97.0% (96.2–97.7), 1900/1958; ocr-model-1 96.8% (95.9–97.5), 1895/1958. Case 1 over-flag rate: vision-1 0.5% (0.2–0.9), 9/1958; ocr-model-1 2.5% (1.9–3.4), 50/1958.
- Overall, field accuracy, vision-1 vs ocr-model-1: ocr-model-1 better. Correct of declared: vision-1 96.4% (95.5–97.1), 2215/2298; ocr-model-1 95.8% (94.9–96.6), 2202/2298. Case 1 over-flag rate: vision-1 0.5% (0.2–0.9), 9/1958; ocr-model-1 2.5% (1.9–3.4), 50/1958.
- Overall, coverage, vision-1 vs ocr-model-1: not separated. Correct of declared: vision-1 96.4% (95.5–97.1), 2215/2298; ocr-model-1 95.8% (94.9–96.6), 2202/2298. Case 1 over-flag rate: vision-1 0.5% (0.2–0.9), 9/1958; ocr-model-1 2.5% (1.9–3.4), 50/1958.
- Case 1, field accuracy, vision-1 vs ocr-regex-1: vision-1 better. Correct of declared: vision-1 97.0% (96.2–97.7), 1900/1958; ocr-regex-1 91.2% (89.9–92.4), 1786/1958. Case 1 over-flag rate: vision-1 0.5% (0.2–0.9), 9/1958; ocr-regex-1 1.3% (0.9–1.9), 26/1958.
- Case 1, coverage, vision-1 vs ocr-regex-1: not separated, but vision-1 answers more declared fields correctly. Correct of declared: vision-1 97.0% (96.2–97.7), 1900/1958; ocr-regex-1 91.2% (89.9–92.4), 1786/1958. Case 1 over-flag rate: vision-1 0.5% (0.2–0.9), 9/1958; ocr-regex-1 1.3% (0.9–1.9), 26/1958.
- Overall, field accuracy, vision-1 vs ocr-regex-1: vision-1 better. Correct of declared: vision-1 96.4% (95.5–97.1), 2215/2298; ocr-regex-1 90.9% (89.6–92.0), 2088/2298. Case 1 over-flag rate: vision-1 0.5% (0.2–0.9), 9/1958; ocr-regex-1 1.3% (0.9–1.9), 26/1958.
- Overall, coverage, vision-1 vs ocr-regex-1: not separated, but vision-1 answers more declared fields correctly. Correct of declared: vision-1 96.4% (95.5–97.1), 2215/2298; ocr-regex-1 90.9% (89.6–92.0), 2088/2298. Case 1 over-flag rate: vision-1 0.5% (0.2–0.9), 9/1958; ocr-regex-1 1.3% (0.9–1.9), 26/1958.
- Case 1, field accuracy, ocr-model-1 vs ocr-regex-1: ocr-model-1 better. Correct of declared: ocr-model-1 96.8% (95.9–97.5), 1895/1958; ocr-regex-1 91.2% (89.9–92.4), 1786/1958. Case 1 over-flag rate: ocr-model-1 2.5% (1.9–3.4), 50/1958; ocr-regex-1 1.3% (0.9–1.9), 26/1958.
- Case 1, coverage, ocr-model-1 vs ocr-regex-1: not separated, but ocr-model-1 answers more declared fields correctly. Correct of declared: ocr-model-1 96.8% (95.9–97.5), 1895/1958; ocr-regex-1 91.2% (89.9–92.4), 1786/1958. Case 1 over-flag rate: ocr-model-1 2.5% (1.9–3.4), 50/1958; ocr-regex-1 1.3% (0.9–1.9), 26/1958.
- Overall, field accuracy, ocr-model-1 vs ocr-regex-1: ocr-model-1 better. Correct of declared: ocr-model-1 95.8% (94.9–96.6), 2202/2298; ocr-regex-1 90.9% (89.6–92.0), 2088/2298. Case 1 over-flag rate: ocr-model-1 2.5% (1.9–3.4), 50/1958; ocr-regex-1 1.3% (0.9–1.9), 26/1958.
- Overall, coverage, ocr-model-1 vs ocr-regex-1: not separated, but ocr-model-1 answers more declared fields correctly. Correct of declared: ocr-model-1 95.8% (94.9–96.6), 2202/2298; ocr-regex-1 90.9% (89.6–92.0), 2088/2298. Case 1 over-flag rate: ocr-model-1 2.5% (1.9–3.4), 50/1958; ocr-regex-1 1.3% (0.9–1.9), 26/1958.

With folding off, no verdict changes.

## By defect case

Folding on is primary; folding off scores the same output without the look-alike mapping.

### `vision-1`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 97.5% (96.8–98.1), 2215/2271 | 97.5% (96.8–98.1), 2215/2271 |
| `overall` | `coverage` | 100.0% (99.8–100.0), 2298/2298 | 100.0% (99.8–100.0), 2298/2298 |
| `overall` | `flag_precision` | 63.0% (44.2–78.5), 17/27 | 63.0% (44.2–78.5), 17/27 |
| `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `overall` | `correct_of_declared` | 96.4% (95.5–97.1), 2215/2298 | 96.4% (95.5–97.1), 2215/2298 |
| `1` | `field_accuracy` | 97.5% (96.7–98.1), 1900/1949 | 97.5% (96.7–98.1), 1900/1949 |
| `1` | `coverage` | 100.0% (99.8–100.0), 1958/1958 | 100.0% (99.8–100.0), 1958/1958 |
| `1` | `over_flag_rate` | 0.5% (0.2–0.9), 9/1958 | 0.5% (0.2–0.9), 9/1958 |
| `1` | `correct_of_declared` | 97.0% (96.2–97.7), 1900/1958 | 97.0% (96.2–97.7), 1900/1958 |
| `2` | `field_accuracy` | 96.9% (92.3–98.8), 125/129 | 96.9% (92.3–98.8), 125/129 |
| `2` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `2` | `over_flag_rate` | 0.8% (0.1–4.2), 1/130 | 0.8% (0.1–4.2), 1/130 |
| `7` | `field_accuracy` | 100.0% (94.8–100.0), 70/70 | 100.0% (94.8–100.0), 70/70 |
| `7` | `coverage` | 100.0% (95.4–100.0), 80/80 | 100.0% (95.4–100.0), 80/80 |
| `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `8` | `field_accuracy` | 97.6% (93.1–99.2), 120/123 | 97.6% (93.1–99.2), 120/123 |
| `8` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |

### `vision-2`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 97.7% (97.0–98.2), 2222/2274 | 97.7% (97.0–98.2), 2222/2274 |
| `overall` | `coverage` | 100.0% (99.8–100.0), 2298/2298 | 100.0% (99.8–100.0), 2298/2298 |
| `overall` | `flag_precision` | 62.5% (42.7–78.8), 15/24 | 62.5% (42.7–78.8), 15/24 |
| `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `overall` | `correct_of_declared` | 96.7% (95.9–97.4), 2222/2298 | 96.7% (95.9–97.4), 2222/2298 |
| `1` | `field_accuracy` | 97.7% (97.0–98.3), 1905/1949 | 97.7% (97.0–98.3), 1905/1949 |
| `1` | `coverage` | 100.0% (99.8–100.0), 1958/1958 | 100.0% (99.8–100.0), 1958/1958 |
| `1` | `over_flag_rate` | 0.5% (0.2–0.9), 9/1958 | 0.5% (0.2–0.9), 9/1958 |
| `1` | `correct_of_declared` | 97.3% (96.5–97.9), 1905/1958 | 97.3% (96.5–97.9), 1905/1958 |
| `2` | `field_accuracy` | 97.7% (93.4–99.2), 127/130 | 97.7% (93.4–99.2), 127/130 |
| `2` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `2` | `over_flag_rate` | 0.0% (0.0–2.9), 0/130 | 0.0% (0.0–2.9), 0/130 |
| `7` | `field_accuracy` | 100.0% (94.8–100.0), 70/70 | 100.0% (94.8–100.0), 70/70 |
| `7` | `coverage` | 100.0% (95.4–100.0), 80/80 | 100.0% (95.4–100.0), 80/80 |
| `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `8` | `field_accuracy` | 96.0% (91.0–98.3), 120/125 | 96.0% (91.0–98.3), 120/125 |
| `8` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |

### `ocr-model-1`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 99.4% (99.0–99.7), 2202/2215 | 99.4% (99.0–99.7), 2202/2215 |
| `overall` | `coverage` | 99.7% (99.4–99.9), 2292/2298 | 99.7% (99.4–99.9), 2292/2298 |
| `overall` | `flag_precision` | 24.7% (16.4–35.4), 19/77 | 24.7% (16.4–35.4), 19/77 |
| `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `overall` | `correct_of_declared` | 95.8% (94.9–96.6), 2202/2298 | 95.8% (94.9–96.6), 2202/2298 |
| `1` | `field_accuracy` | 99.5% (99.0–99.7), 1895/1905 | 99.5% (99.0–99.7), 1895/1905 |
| `1` | `coverage` | 99.9% (99.6–100.0), 1955/1958 | 99.9% (99.6–100.0), 1955/1958 |
| `1` | `over_flag_rate` | 2.5% (1.9–3.4), 50/1958 | 2.5% (1.9–3.4), 50/1958 |
| `1` | `correct_of_declared` | 96.8% (95.9–97.5), 1895/1958 | 96.8% (95.9–97.5), 1895/1958 |
| `2` | `field_accuracy` | 99.2% (95.6–99.9), 125/126 | 99.2% (95.6–99.9), 125/126 |
| `2` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `2` | `over_flag_rate` | 3.1% (1.2–7.6), 4/130 | 3.1% (1.2–7.6), 4/130 |
| `7` | `field_accuracy` | 98.5% (91.9–99.7), 65/66 | 98.5% (91.9–99.7), 65/66 |
| `7` | `coverage` | 96.2% (89.5–98.7), 77/80 | 96.2% (89.5–98.7), 77/80 |
| `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `8` | `field_accuracy` | 99.2% (95.4–99.9), 117/118 | 99.2% (95.4–99.9), 117/118 |
| `8` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |

### `ocr-model-2`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 99.4% (98.9–99.6), 2203/2217 | 99.4% (98.9–99.6), 2203/2217 |
| `overall` | `coverage` | 99.7% (99.4–99.9), 2292/2298 | 99.7% (99.4–99.9), 2292/2298 |
| `overall` | `flag_precision` | 25.3% (16.9–36.2), 19/75 | 25.3% (16.9–36.2), 19/75 |
| `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `overall` | `correct_of_declared` | 95.9% (95.0–96.6), 2203/2298 | 95.9% (95.0–96.6), 2203/2298 |
| `1` | `field_accuracy` | 99.4% (99.0–99.7), 1897/1908 | 99.4% (99.0–99.7), 1897/1908 |
| `1` | `coverage` | 99.9% (99.6–100.0), 1955/1958 | 99.9% (99.6–100.0), 1955/1958 |
| `1` | `over_flag_rate` | 2.4% (1.8–3.2), 47/1958 | 2.4% (1.8–3.2), 47/1958 |
| `1` | `correct_of_declared` | 96.9% (96.0–97.6), 1897/1958 | 96.9% (96.0–97.6), 1897/1958 |
| `2` | `field_accuracy` | 99.2% (95.6–99.9), 124/125 | 99.2% (95.6–99.9), 124/125 |
| `2` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `2` | `over_flag_rate` | 3.9% (1.7–8.7), 5/130 | 3.9% (1.7–8.7), 5/130 |
| `7` | `field_accuracy` | 98.5% (91.9–99.7), 65/66 | 98.5% (91.9–99.7), 65/66 |
| `7` | `coverage` | 96.2% (89.5–98.7), 77/80 | 96.2% (89.5–98.7), 77/80 |
| `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `8` | `field_accuracy` | 99.2% (95.4–99.9), 117/118 | 99.2% (95.4–99.9), 117/118 |
| `8` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |

### `ocr-regex-1`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 92.6% (91.4–93.6), 2088/2255 | 92.6% (91.4–93.6), 2088/2255 |
| `overall` | `coverage` | 100.0% (99.8–100.0), 2298/2298 | 100.0% (99.8–100.0), 2298/2298 |
| `overall` | `flag_precision` | 10.8% (5.9–18.7), 10/93 | 10.8% (5.9–18.7), 10/93 |
| `overall` | `flag_recall` | 50.0% (29.9–70.1), 10/20 | 50.0% (29.9–70.1), 10/20 |
| `overall` | `correct_of_declared` | 90.9% (89.6–92.0), 2088/2298 | 90.9% (89.6–92.0), 2088/2298 |
| `1` | `field_accuracy` | 92.4% (91.2–93.5), 1786/1932 | 92.4% (91.2–93.5), 1786/1932 |
| `1` | `coverage` | 100.0% (99.8–100.0), 1958/1958 | 100.0% (99.8–100.0), 1958/1958 |
| `1` | `over_flag_rate` | 1.3% (0.9–1.9), 26/1958 | 1.3% (0.9–1.9), 26/1958 |
| `1` | `correct_of_declared` | 91.2% (89.9–92.4), 1786/1958 | 91.2% (89.9–92.4), 1786/1958 |
| `2` | `field_accuracy` | 91.5% (85.5–95.2), 119/130 | 91.5% (85.5–95.2), 119/130 |
| `2` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `2` | `over_flag_rate` | 0.0% (0.0–2.9), 0/130 | 0.0% (0.0–2.9), 0/130 |
| `7` | `field_accuracy` | 100.0% (94.4–100.0), 65/65 | 100.0% (94.4–100.0), 65/65 |
| `7` | `coverage` | 100.0% (95.4–100.0), 80/80 | 100.0% (95.4–100.0), 80/80 |
| `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `8` | `field_accuracy` | 92.2% (86.2–95.7), 118/128 | 92.2% (86.2–95.7), 118/128 |
| `8` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `8` | `flag_recall` | 0.0% (0.0–27.8), 0/10 | 0.0% (0.0–27.8), 0/10 |

Cases 2, 7 and 8 rest on 10 pages each, have wide intervals and are not ranked.

## Flagging

| Run | Bucket | Metric | Folding on | Folding off |
|---|---|---|---|---|
| `vision-1` | `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `vision-1` | `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `vision-1` | `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `vision-1` | `overall` | `flag_precision` | 63.0% (44.2–78.5), 17/27 | 63.0% (44.2–78.5), 17/27 |
| `vision-1` | `1` | `over_flag_rate` | 0.5% (0.2–0.9), 9/1958 | 0.5% (0.2–0.9), 9/1958 |
| `vision-1` | `2` | `over_flag_rate` | 0.8% (0.1–4.2), 1/130 | 0.8% (0.1–4.2), 1/130 |
| `vision-2` | `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `vision-2` | `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `vision-2` | `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `vision-2` | `overall` | `flag_precision` | 62.5% (42.7–78.8), 15/24 | 62.5% (42.7–78.8), 15/24 |
| `vision-2` | `1` | `over_flag_rate` | 0.5% (0.2–0.9), 9/1958 | 0.5% (0.2–0.9), 9/1958 |
| `vision-2` | `2` | `over_flag_rate` | 0.0% (0.0–2.9), 0/130 | 0.0% (0.0–2.9), 0/130 |
| `ocr-model-1` | `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-model-1` | `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-model-1` | `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `ocr-model-1` | `overall` | `flag_precision` | 24.7% (16.4–35.4), 19/77 | 24.7% (16.4–35.4), 19/77 |
| `ocr-model-1` | `1` | `over_flag_rate` | 2.5% (1.9–3.4), 50/1958 | 2.5% (1.9–3.4), 50/1958 |
| `ocr-model-1` | `2` | `over_flag_rate` | 3.1% (1.2–7.6), 4/130 | 3.1% (1.2–7.6), 4/130 |
| `ocr-model-2` | `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-model-2` | `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-model-2` | `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `ocr-model-2` | `overall` | `flag_precision` | 25.3% (16.9–36.2), 19/75 | 25.3% (16.9–36.2), 19/75 |
| `ocr-model-2` | `1` | `over_flag_rate` | 2.4% (1.8–3.2), 47/1958 | 2.4% (1.8–3.2), 47/1958 |
| `ocr-model-2` | `2` | `over_flag_rate` | 3.9% (1.7–8.7), 5/130 | 3.9% (1.7–8.7), 5/130 |
| `ocr-regex-1` | `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-regex-1` | `8` | `flag_recall` | 0.0% (0.0–27.8), 0/10 | 0.0% (0.0–27.8), 0/10 |
| `ocr-regex-1` | `overall` | `flag_recall` | 50.0% (29.9–70.1), 10/20 | 50.0% (29.9–70.1), 10/20 |
| `ocr-regex-1` | `overall` | `flag_precision` | 10.8% (5.9–18.7), 10/93 | 10.8% (5.9–18.7), 10/93 |
| `ocr-regex-1` | `1` | `over_flag_rate` | 1.3% (0.9–1.9), 26/1958 | 1.3% (0.9–1.9), 26/1958 |
| `ocr-regex-1` | `2` | `over_flag_rate` | 0.0% (0.0–2.9), 0/130 | 0.0% (0.0–2.9), 0/130 |

## Run-to-run variance

Folding on, over the union of the two runs' field rows on scanned documents. Outcome agreement is the same outcome class; exact agreement also needs the same confidence and matching values.

| Pipeline | Bucket | Outcome agreement | Exact agreement |
|---|---|---|---|
| `ocr-model` | `1` | 97.8% (97.0–98.3), 1914/1958 | 97.8% (97.0–98.3), 1914/1958 |
| `ocr-model` | `overall` | 98.0% (97.3–98.5), 2251/2298 | 98.0% (97.3–98.5), 2251/2298 |
| `vision` | `1` | 97.4% (96.6–98.0), 1907/1958 | 97.4% (96.6–98.0), 1907/1958 |
| `vision` | `overall` | 97.5% (96.8–98.1), 2241/2298 | 97.5% (96.8–98.1), 2241/2298 |

The second run minus the first, per promised cell:

| Pipeline | Bucket | Metric | Delta, folding on | Inside the first run's interval | Delta, folding off | Inside the first run's interval, folding off |
|---|---|---|---|---|---|---|
| `ocr-model` | `overall` | `field_accuracy` | -0.0 pts | yes | -0.0 pts | yes |
| `ocr-model` | `overall` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `overall` | `flag_precision` | +0.7 pts | yes | +0.7 pts | yes |
| `ocr-model` | `overall` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `overall` | `correct_of_declared` | +0.1 pts | yes | +0.1 pts | yes |
| `ocr-model` | `1` | `field_accuracy` | -0.1 pts | yes | -0.1 pts | yes |
| `ocr-model` | `1` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `1` | `over_flag_rate` | -0.1 pts | yes | -0.1 pts | yes |
| `ocr-model` | `1` | `correct_of_declared` | +0.1 pts | yes | +0.1 pts | yes |
| `ocr-model` | `2` | `field_accuracy` | -0.0 pts | yes | -0.0 pts | yes |
| `ocr-model` | `2` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `2` | `over_flag_rate` | +0.8 pts | yes | +0.8 pts | yes |
| `ocr-model` | `7` | `field_accuracy` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `7` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `7` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `8` | `field_accuracy` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `8` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `8` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `overall` | `field_accuracy` | +0.2 pts | yes | +0.2 pts | yes |
| `vision` | `overall` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `overall` | `flag_precision` | -0.5 pts | yes | -0.5 pts | yes |
| `vision` | `overall` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `overall` | `correct_of_declared` | +0.3 pts | yes | +0.3 pts | yes |
| `vision` | `1` | `field_accuracy` | +0.2 pts | yes | +0.2 pts | yes |
| `vision` | `1` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `1` | `over_flag_rate` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `1` | `correct_of_declared` | +0.2 pts | yes | +0.2 pts | yes |
| `vision` | `2` | `field_accuracy` | +0.8 pts | yes | +0.8 pts | yes |
| `vision` | `2` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `2` | `over_flag_rate` | -0.8 pts | no | -0.8 pts | no |
| `vision` | `7` | `field_accuracy` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `7` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `7` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `8` | `field_accuracy` | -1.6 pts | yes | -1.6 pts | yes |
| `vision` | `8` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `8` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |

Per-seed spread, overall and folding on, descriptive only (no interval, no verdict):

| Run | Metric | Lowest seed | Highest seed |
|---|---|---|---|
| `ocr-model-1` | `field_accuracy` | 98.6% | 100.0% |
| `ocr-model-1` | `coverage` | 99.1% | 100.0% |
| `ocr-model-1` | `correct_of_declared` | 94.4% | 97.1% |
| `ocr-model-2` | `field_accuracy` | 98.6% | 100.0% |
| `ocr-model-2` | `coverage` | 99.1% | 100.0% |
| `ocr-model-2` | `correct_of_declared` | 94.4% | 96.8% |
| `ocr-regex-1` | `field_accuracy` | 91.8% | 93.3% |
| `ocr-regex-1` | `coverage` | 100.0% | 100.0% |
| `ocr-regex-1` | `correct_of_declared` | 89.7% | 92.9% |
| `vision-1` | `field_accuracy` | 96.1% | 98.7% |
| `vision-1` | `coverage` | 100.0% | 100.0% |
| `vision-1` | `correct_of_declared` | 94.5% | 98.2% |
| `vision-2` | `field_accuracy` | 95.6% | 99.1% |
| `vision-2` | `coverage` | 100.0% | 100.0% |
| `vision-2` | `correct_of_declared` | 95.2% | 97.8% |

## Cost per 1,000 pages

One denominator for every pipeline: the 220 scanned pages of the scored seeds. Run 1 is the headline; run 2 is beside it, never averaged.

| Pipeline | Per thousand pages | Second run | Basis |
|---|---|---|---|
| `vision-1` | $21.0569 | $20.8669 | logged usd of every test call |
| `ocr-model-1` | $16.8470 | $16.9798 | Tesseract CPU plus the logged usd of every test call |
| `ocr-regex-1` | $0.0052 |  | Tesseract CPU plus regex CPU (`cpu_s`) |
| `azure-read-estimate` | $1.5000 |  | estimate, not run |
| `azure-prebuilt-invoice-estimate` | $10.0000 |  | estimate, not run |

- CPU is priced as `c7g.large` us-east-1 Linux on-demand vCPU-seconds: $0.0725 per hour over 2 vCPU, 1.00694e-05 per vCPU-second, checked 2026-12-08 (https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/ec2/USD/current/ec2-ondemand-without-sec-sel/US%20East%20(N.%20Virginia)/Linux/index.json).
- Azure Read is the S0 0-1M tier and prebuilt invoice the "S0 Pre-built Pages" meter, both checked 2026-12-08 (https://prices.azure.com/api/retail/prices?$filter=armRegionName eq 'eastus' and contains(productName,'Document Intelligence')). Neither was run.
- The model is priced from `pricing.json` (https://docs.claude.com/en/docs/about-claude/pricing, checked 2026-12-07).
- Timed Tesseract CPU per page, median: 0.58 s.

## Time per page and machine load

Sequential on the shared M2; vision includes the network. Retried rows are excluded, and so are the pages they touch from the paired figures.

| Stage | Measure | Median | `p95` | Pages measured |
|---|---|---|---|---|
| `vision-1` | wall | 8.07 s | 10.88 s | 220/220 |
| `vision-2` | wall | 8.17 s | 11.18 s | 220/220 |
| `tesseract` | CPU | 0.58 s | 0.71 s | 220/220 |
| `tesseract` | wall | 0.80 s | 0.95 s | 220/220 |
| `ocr-model-1` | wall, Tesseract plus model | 11.00 s | 15.72 s | 220/220 |
| `ocr-regex-1` | wall, Tesseract plus regex | 0.80 s | 0.95 s | 220/220 |
| `ocr-regex-1` | CPU, Tesseract plus regex | 0.58 s | 0.71 s | 220/220 |

- Retried rows excluded: `ocr_model` 0, `ocr_regex` 0, `tesseract` 0, `vision` 0.
- Pages excluded from paired figures: `ocr-model` 0, `ocr-regex` 0; unpaired: `ocr-model` 0, `ocr-regex` 0.

| Stage | Lowest `load1` | Median `load1` | Highest `load1` | Rows at or below the threshold |
|---|---|---|---|---|
| `ocr_model` | 1.2 | 2.2 | 9.8 | 332/440 |
| `ocr_regex` | 2.6 | 4.8 | 5.5 | 8/220 |
| `tesseract` | 2.6 | 4.8 | 5.5 | 8/220 |
| `vision` | 1.1 | 2.9 | 6.1 | 260/440 |

The threshold is a one-minute load average of 3. The timed pass's gate: load 4.8 at start, met True, waited 420.00 s.

## Spend

Every call in `calls.jsonl`, including tuning, smoke and retried attempts.

| Purpose | USD |
|---|---|
| `smoke` | $0.0000 |
| `test` | $16.6629 |
| `tuning` | $0.0000 |

| Run | USD |
|---|---|
| `ocr-model-1` | $3.7052 |
| `ocr-model-2` | $3.7344 |
| `vision-1` | $4.6325 |
| `vision-2` | $4.5907 |

Total $16.6629 over 881 calls, 0 of them retried attempts. Tuning and smoke calls are in no per-1,000-pages figure.

## Pre-registration

- `rules_sha256`: `1845b1263427f19ce6610477a1f3b60259053785449d63cbd4f54e96f4297340`
- `ledger_rules_sha256`: `1845b1263427f19ce6610477a1f3b60259053785449d63cbd4f54e96f4297340`
- Amendments: 0
- Earliest `purpose: test` call: `2026-12-10T06:50:39.488Z`, `gt2-vision-1`, request_id `req_011ChsbpX8W38rdTb9GUKkQ6`
- Run order, `ocr-model`: run 1 from `2026-12-10T07:43:47.145Z` (`req_011ChsfsVpAs44iWnt37pEBm`) to `2026-12-10T08:17:54.541Z` (`req_011ChsiUQfpAym4dcPa4J4BQ`), before run 2's first call `2026-12-10T08:18:05.757Z` (`req_011ChsiVEuE1L4U6Y4M6SsP1`)
- Run order, `vision`: run 1 from `2026-12-10T06:50:39.488Z` (`req_011ChsbpX8W38rdTb9GUKkQ6`) to `2026-12-10T07:17:09.061Z` (`req_011Chsdqh6nWdnqoE8ARWS9p`), before run 2's first call `2026-12-10T07:17:19.890Z` (`req_011ChsdrVgE4yp2jTuYXgEHW`)

The `ts` is written on this machine, so it is not off-machine evidence of when a call happened; the Anthropic `request_id` is.

## Disclosures

- one call per page, not the Cowork fan-out
- the envelope and `document_id` are stamped from the manifest for all three pipelines
- results apply to `claude-sonnet-5-5` only
- M2 CPU-seconds are priced as Graviton3 vCPU-seconds (an approximation)
- Wilson assumes independent fields, but fields cluster on pages and seeds, so the intervals are optimistic
- cases 2, 7 and 8 have 10 pages each, give wide intervals and are never ranked
- accuracy and coverage do not charge a pipeline for answering "unreadable" on a legible field, so read the companion cells
- the pipelines read the embedded JPEG at native size, whose hashes are in `scan-pixels.sha256`, not the `pages.sha256` image
- the shared machine's load (see `time.load1`)
- Azure was not run
- layer B is out of reach on case 8.
- prompt caching was on for the system prompt of both model pipelines; every cost uses the logged usd, which is the cached cost; the uncached cost can be recomputed from the four token columns in calls.jsonl and pricing.json.

## Inputs and hashes

- Manifests: combined sha256 `f41ff8d8996ef98db0e02de5235c3a1bda4796477f48105f16922bece49aa3d4`, verified True, BizData `db98e8ea1b22f5e49fdcccdd8e7a498f9d16bd77`
- Manifest `31001`: `fd0359840256b2491abf7da17ef444d571faecbdf93a0ac78e949b78eda4ba09`
- Manifest `31002`: `4c0085dd4d1cea50867c4e4dc12c4cf63076dbee2d635e03fca46167932ff4ea`
- Manifest `31003`: `188507f8b95aaa61eb1cfae21eaeccb66863be86595057c7d9615ba371f99b4c`
- Manifest `31004`: `eabb588a8cbb39b7d60c0cf2828d37e8b8abeb6efb340b625dc67eca29cbbdbc`
- Manifest `31005`: `e16e7a6a45b836edfc5245b5ce65a3dc06e51a1a676742fcd53469bbf047abf0`
- Manifest `31006`: `32bba06249ac90db615284f978075caa380666e806298ebba84d22b106a16e14`
- Manifest `31008`: `28b0961eb20c504f59f22d90c7d5c0d1aed20e204e9ff3616bfd5624446bde66`
- Manifest `31009`: `4fcb9572c8ceef70e7cefb2ab8589e1301829efd6a5f8df2e3654c2c2248e8c6`
- Manifest `31010`: `dc3aac8334771d7b74bac625ab7c79f4df84d25ec81b75142225c16b9c198f34`
- Manifest `31011`: `fae7cd1bd277445b77a3954660f10f960459dae86319934a40c5520dbee44d25`
- Pixel reference: scan-pixels.sha256 via MANIFESTS.sha256
- Tesseract output: 220 files, listing sha256 `bab78917b09b0c2c4a4e1a52f7a3d51f7091f4dbab4efb21afb06490b099df05`, image `sha256:d5d7c95cfda7252efe70bb52bcd93b7b0909a9ec11dbb1422e25f8e142cd9e4d`, version `tesseract 5.5.0`
- `calls.jsonl` `82dd315cd6664c7fc4ac6cf1a1d8a747eeb1da5fb88f821e539673de8e91b70c`; `timing.jsonl` `8a6d79654722dd46ddf9bda003c5937e982797102a739e7eaad2877261d4579e`; `pricing.json` `4d4eaad47aaaeac76e80a361a8ee4cc6d23a4f34548d3948747e209ee68f9771`; `thresholds.json` `de28804139a78111c48e2dd80aadd9fec215d3306e0fc38e04823c77353bd5f2`
- `reconcile.py` `3d046f5ead0ee8cfc36b43a0cee8f363ae3cc28431633ac9769a8712d5561f9a`; `compare_ocr.py` `902920ed9bf3307a419e8978dd2ee520b1bb140cf294fc08a01386ebf78466d4`
- Model requested `claude-sonnet-5-5`, returned `claude-sonnet-5-5`
- Run `ocr-model-1` seed `31001`: `166c5b2fd48d7af615ae543512df8d1c280498848c79e7a875f924f4b50f7ecf`
- Run `ocr-model-1` seed `31002`: `f7d9b5763ed930593946b87d257dc92bb68c8fa9174b5b365474d15b8e156e83`
- Run `ocr-model-1` seed `31003`: `578de8f23a0c572e756342d665adbbf498be63b6bd2dad23f347ef742a8a0b03`
- Run `ocr-model-1` seed `31004`: `dde5969cdbf7deaef927510177a08c24bfe4ce51e014f34d489bf4bcfa9af712`
- Run `ocr-model-1` seed `31005`: `f6d94f1c68f9262f98cd15e1789335cea370e592aecdad4e1dc67604b162cb15`
- Run `ocr-model-1` seed `31006`: `1ea9137908174953d552a619260344d4f8e4792c8fd4623cef7b19ab5e45ffa2`
- Run `ocr-model-1` seed `31008`: `479bc116691fba8bfb984af6a5223b8459dd1113a4fc6cf0ddda20f5a6763acf`
- Run `ocr-model-1` seed `31009`: `590bd63c6bb34c42b909e2b4aaea324289d72d265deaca1db77ef890699f393c`
- Run `ocr-model-1` seed `31010`: `52283e5f824a5878e8fa1435215256db8b3d2c3485b4f5287f67ccaa753195e0`
- Run `ocr-model-1` seed `31011`: `f76b995b669171fe17034d43f0210b0d0602167a90d72b14e07028e1e8d7ed48`
- Run `ocr-model-2` seed `31001`: `3ac078f66d5bc14db41362833b987f7d2a3910484af50cb3fa272ac2794bae14`
- Run `ocr-model-2` seed `31002`: `fa50928251dcc257d0fc8910caba0a452b7aa319a0b33caf96228b3dc18d9723`
- Run `ocr-model-2` seed `31003`: `473ccb81229956137ba493ac065f63ff02241eb81db149a15be080150a314a2c`
- Run `ocr-model-2` seed `31004`: `c54e2851e3561d4edcf1a21304bb902df6525b50a333d6092c5dac2f29cc620e`
- Run `ocr-model-2` seed `31005`: `bb4d6059b26b11f9302696b4c10688c8d49b4bfdfe42c972fe245e0bf8ac2203`
- Run `ocr-model-2` seed `31006`: `eab8837633ff218c0e07f3f02d3b8f3e908f7c5aba30d75d108ee7c83046e1de`
- Run `ocr-model-2` seed `31008`: `063d3281a07246430e73953f1193023a79c4133efaa9c946d53b81e0403dd31a`
- Run `ocr-model-2` seed `31009`: `f26e4d96b990963bd5cb1888defdd6f530426eff0e6a984302cf8a072010fd30`
- Run `ocr-model-2` seed `31010`: `5d41a672aabc713914eefd43f5c9f4c90672ebaf8c104f999257b4e4b538961d`
- Run `ocr-model-2` seed `31011`: `9ae2168a5d6b85ca4691279db26784e27334f71bba01985f7bf383b238ea17e7`
- Run `ocr-regex-1` seed `31001`: `65c6c1db1cf66817183ec3267269e7adcdc4b147406288deb55c35a9a590d0dd`
- Run `ocr-regex-1` seed `31002`: `761f61b244d80693f2e217e9fac45acd8b0dfc42d9cbfc544d4aa41921de2750`
- Run `ocr-regex-1` seed `31003`: `6b2c1faa046b9dc3f92b11ed51a6db5319098418ea8bb5d446eaffb6d2e5cc6f`
- Run `ocr-regex-1` seed `31004`: `72057f0436aa70db7fcc8257cc48e806ebcd41c3b5c86ef700bade08577688a9`
- Run `ocr-regex-1` seed `31005`: `8bdcce294daca051f3bb4cdf40f0c90555c617e1f2849b595fdfa42c635ec12c`
- Run `ocr-regex-1` seed `31006`: `8c56e33019d2c2485d76f3100293bcc716d3786f21ac334928c8353ebbf859ef`
- Run `ocr-regex-1` seed `31008`: `e1c74f066b1a404ad5a1d4585a8dee49af8e672b57358feb1c34f40bdaaf4b3b`
- Run `ocr-regex-1` seed `31009`: `45ba8b4598eb91552ff9200abdad758dff95b99776807b2261408b771e219912`
- Run `ocr-regex-1` seed `31010`: `6600cc619b5da370423c25dcaec3487f854c326597917b379efd9afa6f5d4b37`
- Run `ocr-regex-1` seed `31011`: `3380f032ed4a2ce105f840133c01bcbac5ffe1387e7e2ff2b68db8289b1af710`
- Run `vision-1` seed `31001`: `86d33ccffcaf9000ff2f171fdcb8dff5dd0a0b81782148709c6e6a06f2d2c63b`
- Run `vision-1` seed `31002`: `cb4fced3a41463a3a2f997b38ea78378c7972101176f049eafb51a0e0119ef37`
- Run `vision-1` seed `31003`: `364e168dad5b307799c9b49bd9d4739dcfafe3dfcd3da97cd78b8b68e13f1ff7`
- Run `vision-1` seed `31004`: `1b38dd95cdc6bee233cab8d3366552040dfd2425e43f357cc962905fb74ed879`
- Run `vision-1` seed `31005`: `ec71ba1a19fdb4d2f9a2ac2fd8a77ba9f3815d5c4c2dd1369fdf317357501249`
- Run `vision-1` seed `31006`: `73f3ea6461edc259ace850dcce913fc6923b37701ad1c8b2f26a680a6bb74a9c`
- Run `vision-1` seed `31008`: `bcaa0a34d0d482b9b2d5f80a068301a6508501a27b0ddb992c8d1678b09eed0d`
- Run `vision-1` seed `31009`: `056e487b14642d22a1d2a4725d6e5be46e221523b2aeab4d119e11c104cbd1dc`
- Run `vision-1` seed `31010`: `a108c2e4a4e729cca536979e3a02be62553d88514c443e2aea972ba723bcc571`
- Run `vision-1` seed `31011`: `1e463399fee64fd7c5bcee112eb806b4cd7ffc28b4b7505ea04d1e258eb69641`
- Run `vision-2` seed `31001`: `641f8f8ccfdac9ccaaca9940e818f9cdcf06c8a150645f10e24de3875c2b7805`
- Run `vision-2` seed `31002`: `40555bf2b764d3b70a65fca4728f03773736ec9bbb08ee124a2b74d460c36f50`
- Run `vision-2` seed `31003`: `749e048e92f7cee4383024a0dd959d4f3d4056a8771a3f49aa263d97c7b43564`
- Run `vision-2` seed `31004`: `5ace79a8cae066b4d8d28c41c1cc15439ba5f8ca2917a932ab27c25959cb7f11`
- Run `vision-2` seed `31005`: `7a19275922c9ea9f2c8fd9dfc70aa54bf6a97d9ab76f96bf743565f72af5344c`
- Run `vision-2` seed `31006`: `225366e96f99c0e92261f7c2b0f869e9580298d889bcdf6f8a209f478245ae36`
- Run `vision-2` seed `31008`: `6d23bdab5fb11fc7e20ae6d595b27963135203899c7dbbe04ab38702c9133dde`
- Run `vision-2` seed `31009`: `5ca3e0cb34989595eb9d9522a3dd3a47d2f59aa46376c9ad848c7b2b8a065e7e`
- Run `vision-2` seed `31010`: `4016475510d36b89eaa1911e7ffffd3db37709790631974ed3a0591c898d6851`
- Run `vision-2` seed `31011`: `085e6bfd0e161ab72787ee64094b3f9dc70ab5f749a07ca3d62fd96ff81cf1b6`
