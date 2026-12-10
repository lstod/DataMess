# OCR comparison gt2: the five pipelines re-scored on the fixed key

> Published 2026-12-10, unchanged from its rendering except for this note. Since it was rendered, the DocMess scorecard has been re-scored on the fixed key, so the disclosure below that `corpus/`, `corpus-holdout/` and the published scorecard are stale no longer holds. See the README's scorecard.

Rendered from `report-gt2.json` (`docmess-ocr-compare-gt2/1`) by `scripts/compare_gt2.py`. The key is `e094d7ec417b0e67bf781fb1c75c83cb823090db`, where an invoice's payment_terms is the printed text including its full stop. The original set's figures are on the original key. Every figure below comes from that file.

## gt2 disclosures

- pre-registered, not blind, not held out; the direction was foreseeable from the committed outputs
- same 220 pages; frozen model, prompts, thresholds, Tesseract image and ocr_regex.py
- time and Tesseract figures are carried over from the original timed pass; gt2 pass:run timing rows are logged but not reported
- Tesseract OCR reused after a scratch re-run matched 220 of 220 files (see ocr_reuse)
- Azure, EC2 and Anthropic prices as in report.json
- thresholds.json was tuned on fixture keys from the unfixed generator and stays frozen
- the original corpus-ocr key (94bdc53) is now verifiable only by hash at its commit
- corpus/, corpus-holdout/ and the published DocMess scorecard are stale against the fixed generator (report-only)
- a vision re-run is a second stochastic sample
- guarded files changed after the fixture rehearsal (commit R): scorecard/ocr-compare/evidence-sets.json, scripts/evidence_sets.py, scripts/ocr_preflight.py

## Predictions vs outcome

Each prediction's verdict is exactly `held` or `failed`, decided by its Test. A failed prediction is reported as failed in `predictions_vs_outcome`, the drafts and the PR body. It causes no re-run, re-score, relabelling, RULES change or edit to `compare_gt2.py`.

- Prediction 1: held. `gt2-ocr-regex-1/<seed>.json`, `<seed>.failures.json` and `<seed>.trace.json` are byte-identical to `ocr-regex-1`'s for all 10 seeds (its `run.json` differs: id, times, `git_head`, stamps, guarded fields, disclosures). So 0 of 156 `payment_terms` values match the key.
  - Test: held iff all 30 file pairs have equal sha256 and `payment_terms_outcome["gt2-ocr-regex-1"]["matches_key"]` is 0; otherwise failed.
  - Figures: `{"equal_sha256": 30, "file_pairs": 30, "matches_key": 0, "run_id": "gt2-ocr-regex-1"}`
- Prediction 2: held. Every gt2 model run's `payment_terms` values that match the key minus its final stop are scored `wrong`. On the original runs these were 62 (`vision-1`), 55 (`vision-2`), 7 (`ocr-model-1`) and 12 (`ocr-model-2`) of 156, per `predictions-derivation.txt` (sha256 recorded). These four numbers are the reference that the gt2 counts are reported beside, not point predictions.
  - Test: held iff, for each of the four gt2 model runs, every value counted in `matches_key_minus_stop` has class `wrong` (folding on); otherwise failed. Each run's gt2 count and its difference from the reference are reported.
  - Figures: `{"ocr-model-1": {"difference": 0, "matches_key_minus_stop": 7, "not_wrong": [], "reference": 7, "run_id": "gt2-ocr-model-1"}, "ocr-model-2": {"difference": -4, "matches_key_minus_stop": 8, "not_wrong": [], "reference": 12, "run_id": "gt2-ocr-model-2"}, "vision-1": {"difference": -6, "matches_key_minus_stop": 56, "not_wrong": [], "reference": 62, "run_id": "gt2-vision-1"}, "vision-2": {"difference": -3, "matches_key_minus_stop": 52, "not_wrong": [], "reference": 55, "run_id": "gt2-vision-2"}}`
- Prediction 3: held. Both gt2 vision runs drop the stop on more `payment_terms` values than both gt2 ocr-model runs.
  - Test: held iff min(`gt2-vision-1`, `gt2-vision-2`) > max(`gt2-ocr-model-1`, `gt2-ocr-model-2`) on `payment_terms_outcome[<slot>]["matches_key_minus_stop"]`; otherwise failed.
  - Figures: `{"matches_key_minus_stop": {"ocr-model-1": 7, "ocr-model-2": 8, "vision-1": 56, "vision-2": 52}, "ocr_model_max": 8, "vision_min": 52}`

## gt2 vs original

Folding on. Each line gives this set's figure, then the original set's.

- Case 1, field accuracy, vision-1 vs ocr-model-1: not separated; original: vision-1 better
- Case 1, coverage, vision-1 vs ocr-model-1: not separated; original: not separated
- Overall, field accuracy, vision-1 vs ocr-model-1: not separated; original: vision-1 better
- Overall, coverage, vision-1 vs ocr-model-1: not separated; original: not separated
- Case 1, field accuracy, vision-1 vs ocr-regex-1: vision-1 better; original: ocr-regex-1 better
- Case 1, coverage, vision-1 vs ocr-regex-1: not separated; original: not separated
- Overall, field accuracy, vision-1 vs ocr-regex-1: vision-1 better; original: ocr-regex-1 better
- Overall, coverage, vision-1 vs ocr-regex-1: not separated; original: not separated
- Case 1, field accuracy, ocr-model-1 vs ocr-regex-1: ocr-model-1 better; original: ocr-regex-1 better
- Case 1, coverage, ocr-model-1 vs ocr-regex-1: not separated; original: not separated
- Overall, field accuracy, ocr-model-1 vs ocr-regex-1: ocr-model-1 better; original: ocr-regex-1 better
- Overall, coverage, ocr-model-1 vs ocr-regex-1: not separated; original: not separated
- `vision-1` Case 1, field accuracy: 95.1% (94.0–96.0), 1862/1958; original 93.4% (92.2–94.4), 1829/1958
- `vision-1` Case 1, coverage: 100.0% (99.8–100.0), 1958/1958; original 100.0% (99.8–100.0), 1958/1958
- `vision-1` Overall, field accuracy: 95.3% (94.4–96.1), 2175/2281; original 93.7% (92.6–94.6), 2141/2286
- `vision-1` Overall, coverage: 100.0% (99.8–100.0), 2298/2298; original 100.0% (99.8–100.0), 2298/2298
- `vision-2` Case 1, field accuracy: 95.7% (94.7–96.5), 1874/1958; original 93.5% (92.3–94.5), 1831/1958
- `vision-2` Case 1, coverage: 100.0% (99.8–100.0), 1958/1958; original 100.0% (99.8–100.0), 1958/1958
- `vision-2` Overall, field accuracy: 95.9% (95.0–96.6), 2189/2283; original 93.6% (92.5–94.5), 2137/2284
- `vision-2` Overall, coverage: 100.0% (99.8–100.0), 2298/2298; original 100.0% (99.8–100.0), 2298/2298
- `ocr-model-1` Case 1, field accuracy: 95.2% (94.1–96.1), 1819/1911; original 88.4% (86.9–89.8), 1695/1917
- `ocr-model-1` Case 1, coverage: 99.9% (99.6–100.0), 1955/1958; original 99.8% (99.5–99.9), 1954/1958
- `ocr-model-1` Overall, field accuracy: 95.4% (94.5–96.2), 2119/2221; original 88.8% (87.4–90.0), 1982/2233
- `ocr-model-1` Overall, coverage: 99.7% (99.4–99.9), 2292/2298; original 99.7% (99.4–99.9), 2291/2298
- `ocr-model-2` Case 1, field accuracy: 94.6% (93.5–95.5), 1809/1912; original 88.5% (87.0–89.9), 1688/1907
- `ocr-model-2` Case 1, coverage: 99.9% (99.6–100.0), 1955/1958; original 99.9% (99.6–100.0), 1955/1958
- `ocr-model-2` Overall, field accuracy: 94.8% (93.8–95.7), 2107/2222; original 88.8% (87.5–90.1), 1977/2225
- `ocr-model-2` Overall, coverage: 99.7% (99.4–99.9), 2292/2298; original 99.7% (99.4–99.9), 2292/2298
- `ocr-regex-1` Case 1, field accuracy: 92.5% (91.2–93.5), 1787/1933; original 99.3% (98.8–99.6), 1919/1933
- `ocr-regex-1` Case 1, coverage: 100.0% (99.8–100.0), 1958/1958; original 100.0% (99.8–100.0), 1958/1958
- `ocr-regex-1` Overall, field accuracy: 92.6% (91.4–93.6), 2089/2256; original 99.2% (98.8–99.5), 2239/2256
- `ocr-regex-1` Overall, coverage: 100.0% (99.8–100.0), 2298/2298; original 100.0% (99.8–100.0), 2298/2298

## Wrong answers by field

Display-only: per slot, the count of `wrong` + `hallucinated` per field, over the scanned documents, for every field with at least one, with folding on and the ranking unchanged.

- `vision-1` (`gt2-vision-1`): `payment_terms` 56, `retainer_credit` 50
- `vision-2` (`gt2-vision-2`): `payment_terms` 52, `retainer_credit` 42
- `ocr-model-1` (`gt2-ocr-model-1`): `engagement_ref` 2, `issue_date` 1, `payment_terms` 8, `purchase_order` 2, `retainer_credit` 89
- `ocr-model-2` (`gt2-ocr-model-2`): `engagement_ref` 2, `issue_date` 1, `payment_terms` 9, `purchase_order` 2, `retainer_credit` 101
- `ocr-regex-1` (`gt2-ocr-regex-1`): `client_name` 1, `engagement_ref` 1, `invoices_settled` 1, `issue_date` 1, `net_amount` 1, `payment_terms` 154, `purchase_order` 2, `retainer_credit` 1, `tax_amount` 1, `total_due` 4

## payment_terms outcome

Per slot, folding on. Over the scanned documents whose E' manifest declares `payment_terms`, take one row per document that has a record in the run's `<seed>.json`. `matches_key` = the value is not null and `reconcile.matches(key, value)`. `matches_key_minus_stop` = not `matches_key`, the value is not null, and `reconcile.matches(key[:-1], value)`, where `key` ends in `.`. `other` = the rest, null values included. `n` = the sum. This is `predictions-derivation.py`'s method.

- `vision-1`: `matches_key` 100, `matches_key_minus_stop` 56, `other` 0, `n` 156
- `vision-2`: `matches_key` 104, `matches_key_minus_stop` 52, `other` 0, `n` 156
- `ocr-model-1`: `matches_key` 148, `matches_key_minus_stop` 7, `other` 1, `n` 156
- `ocr-model-2`: `matches_key` 147, `matches_key_minus_stop` 8, `other` 1, `n` 156
- `ocr-regex-1`: `matches_key` 0, `matches_key_minus_stop` 150, `other` 6, `n` 156

## Slot legend

compare_ocr.py's sections below name each run by its slot:

- `vision-1` is `gt2-vision-1`
- `vision-2` is `gt2-vision-2`
- `ocr-model-1` is `gt2-ocr-model-1`
- `ocr-model-2` is `gt2-ocr-model-2`
- `ocr-regex-1` is `gt2-ocr-regex-1`

---

# OCR comparison: vision against OCR on scanned pages

Scans only, 10 test seeds (31001, 31002, 31003, 31004, 31005, 31006, 31008, 31009, 31010, 31011), 220 scanned pages. Rendered from `report.json` (`docmess-ocr-compare-gt2/1`, set `test`) by `scripts/compare_ocr.py`; every figure below comes from that file. Intervals are Wilson 95%.

## Headline

Run 1, folding on, case 1 and overall, field accuracy and coverage. A pipeline is called better only when its interval lies strictly above the other's. Each line also carries both runs' correct of declared (the verdict's bucket) and case 1 over-flag rate. Neither is ranked; both are there so that answering "unreadable" cannot pass as accuracy.

- Case 1, field accuracy, vision-1 vs ocr-model-1: not separated, but vision-1 answers more declared fields correctly. Correct of declared: vision-1 95.1% (94.0–96.0), 1862/1958; ocr-model-1 92.9% (91.7–94.0), 1819/1958. Case 1 over-flag rate: vision-1 0.0% (0.0–0.2), 0/1958; ocr-model-1 2.2% (1.7–3.0), 44/1958.
- Case 1, coverage, vision-1 vs ocr-model-1: not separated, but vision-1 answers more declared fields correctly. Correct of declared: vision-1 95.1% (94.0–96.0), 1862/1958; ocr-model-1 92.9% (91.7–94.0), 1819/1958. Case 1 over-flag rate: vision-1 0.0% (0.0–0.2), 0/1958; ocr-model-1 2.2% (1.7–3.0), 44/1958.
- Overall, field accuracy, vision-1 vs ocr-model-1: not separated, but vision-1 answers more declared fields correctly. Correct of declared: vision-1 94.7% (93.7–95.5), 2175/2298; ocr-model-1 92.2% (91.0–93.2), 2119/2298. Case 1 over-flag rate: vision-1 0.0% (0.0–0.2), 0/1958; ocr-model-1 2.2% (1.7–3.0), 44/1958.
- Overall, coverage, vision-1 vs ocr-model-1: not separated, but vision-1 answers more declared fields correctly. Correct of declared: vision-1 94.7% (93.7–95.5), 2175/2298; ocr-model-1 92.2% (91.0–93.2), 2119/2298. Case 1 over-flag rate: vision-1 0.0% (0.0–0.2), 0/1958; ocr-model-1 2.2% (1.7–3.0), 44/1958.
- Case 1, field accuracy, vision-1 vs ocr-regex-1: vision-1 better. Correct of declared: vision-1 95.1% (94.0–96.0), 1862/1958; ocr-regex-1 91.3% (89.9–92.4), 1787/1958. Case 1 over-flag rate: vision-1 0.0% (0.0–0.2), 0/1958; ocr-regex-1 1.3% (0.9–1.9), 25/1958.
- Case 1, coverage, vision-1 vs ocr-regex-1: not separated, but vision-1 answers more declared fields correctly. Correct of declared: vision-1 95.1% (94.0–96.0), 1862/1958; ocr-regex-1 91.3% (89.9–92.4), 1787/1958. Case 1 over-flag rate: vision-1 0.0% (0.0–0.2), 0/1958; ocr-regex-1 1.3% (0.9–1.9), 25/1958.
- Overall, field accuracy, vision-1 vs ocr-regex-1: vision-1 better. Correct of declared: vision-1 94.7% (93.7–95.5), 2175/2298; ocr-regex-1 90.9% (89.7–92.0), 2089/2298. Case 1 over-flag rate: vision-1 0.0% (0.0–0.2), 0/1958; ocr-regex-1 1.3% (0.9–1.9), 25/1958.
- Overall, coverage, vision-1 vs ocr-regex-1: not separated, but vision-1 answers more declared fields correctly. Correct of declared: vision-1 94.7% (93.7–95.5), 2175/2298; ocr-regex-1 90.9% (89.7–92.0), 2089/2298. Case 1 over-flag rate: vision-1 0.0% (0.0–0.2), 0/1958; ocr-regex-1 1.3% (0.9–1.9), 25/1958.
- Case 1, field accuracy, ocr-model-1 vs ocr-regex-1: ocr-model-1 better. Correct of declared: ocr-model-1 92.9% (91.7–94.0), 1819/1958; ocr-regex-1 91.3% (89.9–92.4), 1787/1958. Case 1 over-flag rate: ocr-model-1 2.2% (1.7–3.0), 44/1958; ocr-regex-1 1.3% (0.9–1.9), 25/1958.
- Case 1, coverage, ocr-model-1 vs ocr-regex-1: not separated. Correct of declared: ocr-model-1 92.9% (91.7–94.0), 1819/1958; ocr-regex-1 91.3% (89.9–92.4), 1787/1958. Case 1 over-flag rate: ocr-model-1 2.2% (1.7–3.0), 44/1958; ocr-regex-1 1.3% (0.9–1.9), 25/1958.
- Overall, field accuracy, ocr-model-1 vs ocr-regex-1: ocr-model-1 better. Correct of declared: ocr-model-1 92.2% (91.0–93.2), 2119/2298; ocr-regex-1 90.9% (89.7–92.0), 2089/2298. Case 1 over-flag rate: ocr-model-1 2.2% (1.7–3.0), 44/1958; ocr-regex-1 1.3% (0.9–1.9), 25/1958.
- Overall, coverage, ocr-model-1 vs ocr-regex-1: not separated. Correct of declared: ocr-model-1 92.2% (91.0–93.2), 2119/2298; ocr-regex-1 90.9% (89.7–92.0), 2089/2298. Case 1 over-flag rate: ocr-model-1 2.2% (1.7–3.0), 44/1958; ocr-regex-1 1.3% (0.9–1.9), 25/1958.

With folding off, no verdict changes.

## By defect case

Folding on is primary; folding off scores the same output without the look-alike mapping.

### `vision-1`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 95.3% (94.4–96.1), 2175/2281 | 95.3% (94.4–96.1), 2175/2281 |
| `overall` | `coverage` | 100.0% (99.8–100.0), 2298/2298 | 100.0% (99.8–100.0), 2298/2298 |
| `overall` | `flag_precision` | 100.0% (81.6–100.0), 17/17 | 100.0% (81.6–100.0), 17/17 |
| `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `overall` | `correct_of_declared` | 94.7% (93.7–95.5), 2175/2298 | 94.7% (93.7–95.5), 2175/2298 |
| `1` | `field_accuracy` | 95.1% (94.0–96.0), 1862/1958 | 95.1% (94.0–96.0), 1862/1958 |
| `1` | `coverage` | 100.0% (99.8–100.0), 1958/1958 | 100.0% (99.8–100.0), 1958/1958 |
| `1` | `over_flag_rate` | 0.0% (0.0–0.2), 0/1958 | 0.0% (0.0–0.2), 0/1958 |
| `1` | `correct_of_declared` | 95.1% (94.0–96.0), 1862/1958 | 95.1% (94.0–96.0), 1862/1958 |
| `2` | `field_accuracy` | 94.6% (89.3–97.4), 123/130 | 94.6% (89.3–97.4), 123/130 |
| `2` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `2` | `over_flag_rate` | 0.0% (0.0–2.9), 0/130 | 0.0% (0.0–2.9), 0/130 |
| `7` | `field_accuracy` | 100.0% (94.8–100.0), 70/70 | 100.0% (94.8–100.0), 70/70 |
| `7` | `coverage` | 100.0% (95.4–100.0), 80/80 | 100.0% (95.4–100.0), 80/80 |
| `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `8` | `field_accuracy` | 97.6% (93.1–99.2), 120/123 | 97.6% (93.1–99.2), 120/123 |
| `8` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |

### `vision-2`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 95.9% (95.0–96.6), 2189/2283 | 95.9% (95.0–96.6), 2189/2283 |
| `overall` | `coverage` | 100.0% (99.8–100.0), 2298/2298 | 100.0% (99.8–100.0), 2298/2298 |
| `overall` | `flag_precision` | 100.0% (79.6–100.0), 15/15 | 100.0% (79.6–100.0), 15/15 |
| `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `overall` | `correct_of_declared` | 95.3% (94.3–96.0), 2189/2298 | 95.3% (94.3–96.0), 2189/2298 |
| `1` | `field_accuracy` | 95.7% (94.7–96.5), 1874/1958 | 95.7% (94.7–96.5), 1874/1958 |
| `1` | `coverage` | 100.0% (99.8–100.0), 1958/1958 | 100.0% (99.8–100.0), 1958/1958 |
| `1` | `over_flag_rate` | 0.0% (0.0–0.2), 0/1958 | 0.0% (0.0–0.2), 0/1958 |
| `1` | `correct_of_declared` | 95.7% (94.7–96.5), 1874/1958 | 95.7% (94.7–96.5), 1874/1958 |
| `2` | `field_accuracy` | 96.9% (92.4–98.8), 126/130 | 96.9% (92.4–98.8), 126/130 |
| `2` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `2` | `over_flag_rate` | 0.0% (0.0–2.9), 0/130 | 0.0% (0.0–2.9), 0/130 |
| `7` | `field_accuracy` | 100.0% (94.8–100.0), 70/70 | 100.0% (94.8–100.0), 70/70 |
| `7` | `coverage` | 100.0% (95.4–100.0), 80/80 | 100.0% (95.4–100.0), 80/80 |
| `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `8` | `field_accuracy` | 95.2% (89.9–97.8), 119/125 | 95.2% (89.9–97.8), 119/125 |
| `8` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |

### `ocr-model-1`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 95.4% (94.5–96.2), 2119/2221 | 95.4% (94.5–96.2), 2119/2221 |
| `overall` | `coverage` | 99.7% (99.4–99.9), 2292/2298 | 99.7% (99.4–99.9), 2292/2298 |
| `overall` | `flag_precision` | 26.8% (17.8–38.0), 19/71 | 26.8% (17.8–38.0), 19/71 |
| `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `overall` | `correct_of_declared` | 92.2% (91.0–93.2), 2119/2298 | 92.2% (91.0–93.2), 2119/2298 |
| `1` | `field_accuracy` | 95.2% (94.1–96.1), 1819/1911 | 95.2% (94.1–96.1), 1819/1911 |
| `1` | `coverage` | 99.9% (99.6–100.0), 1955/1958 | 99.9% (99.6–100.0), 1955/1958 |
| `1` | `over_flag_rate` | 2.2% (1.7–3.0), 44/1958 | 2.2% (1.7–3.0), 44/1958 |
| `1` | `correct_of_declared` | 92.9% (91.7–94.0), 1819/1958 | 92.9% (91.7–94.0), 1819/1958 |
| `2` | `field_accuracy` | 96.0% (91.0–98.3), 121/126 | 96.0% (91.0–98.3), 121/126 |
| `2` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `2` | `over_flag_rate` | 3.1% (1.2–7.6), 4/130 | 3.1% (1.2–7.6), 4/130 |
| `7` | `field_accuracy` | 98.5% (91.9–99.7), 65/66 | 98.5% (91.9–99.7), 65/66 |
| `7` | `coverage` | 96.2% (89.5–98.7), 77/80 | 96.2% (89.5–98.7), 77/80 |
| `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `8` | `field_accuracy` | 96.6% (91.6–98.7), 114/118 | 96.6% (91.6–98.7), 114/118 |
| `8` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |

### `ocr-model-2`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 94.8% (93.8–95.7), 2107/2222 | 94.8% (93.8–95.7), 2107/2222 |
| `overall` | `coverage` | 99.7% (99.4–99.9), 2292/2298 | 99.7% (99.4–99.9), 2292/2298 |
| `overall` | `flag_precision` | 27.1% (18.1–38.5), 19/70 | 27.1% (18.1–38.5), 19/70 |
| `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `overall` | `correct_of_declared` | 91.7% (90.5–92.8), 2107/2298 | 91.7% (90.5–92.8), 2107/2298 |
| `1` | `field_accuracy` | 94.6% (93.5–95.5), 1809/1912 | 94.6% (93.5–95.5), 1809/1912 |
| `1` | `coverage` | 99.9% (99.6–100.0), 1955/1958 | 99.9% (99.6–100.0), 1955/1958 |
| `1` | `over_flag_rate` | 2.2% (1.6–2.9), 43/1958 | 2.2% (1.6–2.9), 43/1958 |
| `1` | `correct_of_declared` | 92.4% (91.1–93.5), 1809/1958 | 92.4% (91.1–93.5), 1809/1958 |
| `2` | `field_accuracy` | 94.4% (89.0–97.3), 119/126 | 94.4% (89.0–97.3), 119/126 |
| `2` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `2` | `over_flag_rate` | 3.1% (1.2–7.6), 4/130 | 3.1% (1.2–7.6), 4/130 |
| `7` | `field_accuracy` | 98.5% (91.9–99.7), 65/66 | 98.5% (91.9–99.7), 65/66 |
| `7` | `coverage` | 96.2% (89.5–98.7), 77/80 | 96.2% (89.5–98.7), 77/80 |
| `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `8` | `field_accuracy` | 96.6% (91.6–98.7), 114/118 | 96.6% (91.6–98.7), 114/118 |
| `8` | `coverage` | 100.0% (97.1–100.0), 130/130 | 100.0% (97.1–100.0), 130/130 |
| `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |

### `ocr-regex-1`

| Bucket | Metric | Folding on | Folding off |
|---|---|---|---|
| `overall` | `field_accuracy` | 92.6% (91.4–93.6), 2089/2256 | 92.6% (91.4–93.6), 2089/2256 |
| `overall` | `coverage` | 100.0% (99.8–100.0), 2298/2298 | 100.0% (99.8–100.0), 2298/2298 |
| `overall` | `flag_precision` | 10.9% (6.0–18.9), 10/92 | 10.9% (6.0–18.9), 10/92 |
| `overall` | `flag_recall` | 50.0% (29.9–70.1), 10/20 | 50.0% (29.9–70.1), 10/20 |
| `overall` | `correct_of_declared` | 90.9% (89.7–92.0), 2089/2298 | 90.9% (89.7–92.0), 2089/2298 |
| `1` | `field_accuracy` | 92.5% (91.2–93.5), 1787/1933 | 92.5% (91.2–93.5), 1787/1933 |
| `1` | `coverage` | 100.0% (99.8–100.0), 1958/1958 | 100.0% (99.8–100.0), 1958/1958 |
| `1` | `over_flag_rate` | 1.3% (0.9–1.9), 25/1958 | 1.3% (0.9–1.9), 25/1958 |
| `1` | `correct_of_declared` | 91.3% (89.9–92.4), 1787/1958 | 91.3% (89.9–92.4), 1787/1958 |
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
| `vision-1` | `overall` | `flag_precision` | 100.0% (81.6–100.0), 17/17 | 100.0% (81.6–100.0), 17/17 |
| `vision-1` | `1` | `over_flag_rate` | 0.0% (0.0–0.2), 0/1958 | 0.0% (0.0–0.2), 0/1958 |
| `vision-1` | `2` | `over_flag_rate` | 0.0% (0.0–2.9), 0/130 | 0.0% (0.0–2.9), 0/130 |
| `vision-2` | `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `vision-2` | `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `vision-2` | `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `vision-2` | `overall` | `flag_precision` | 100.0% (79.6–100.0), 15/15 | 100.0% (79.6–100.0), 15/15 |
| `vision-2` | `1` | `over_flag_rate` | 0.0% (0.0–0.2), 0/1958 | 0.0% (0.0–0.2), 0/1958 |
| `vision-2` | `2` | `over_flag_rate` | 0.0% (0.0–2.9), 0/130 | 0.0% (0.0–2.9), 0/130 |
| `ocr-model-1` | `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-model-1` | `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-model-1` | `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `ocr-model-1` | `overall` | `flag_precision` | 26.8% (17.8–38.0), 19/71 | 26.8% (17.8–38.0), 19/71 |
| `ocr-model-1` | `1` | `over_flag_rate` | 2.2% (1.7–3.0), 44/1958 | 2.2% (1.7–3.0), 44/1958 |
| `ocr-model-1` | `2` | `over_flag_rate` | 3.1% (1.2–7.6), 4/130 | 3.1% (1.2–7.6), 4/130 |
| `ocr-model-2` | `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-model-2` | `8` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-model-2` | `overall` | `flag_recall` | 100.0% (83.9–100.0), 20/20 | 100.0% (83.9–100.0), 20/20 |
| `ocr-model-2` | `overall` | `flag_precision` | 27.1% (18.1–38.5), 19/70 | 27.1% (18.1–38.5), 19/70 |
| `ocr-model-2` | `1` | `over_flag_rate` | 2.2% (1.6–2.9), 43/1958 | 2.2% (1.6–2.9), 43/1958 |
| `ocr-model-2` | `2` | `over_flag_rate` | 3.1% (1.2–7.6), 4/130 | 3.1% (1.2–7.6), 4/130 |
| `ocr-regex-1` | `7` | `flag_recall` | 100.0% (72.2–100.0), 10/10 | 100.0% (72.2–100.0), 10/10 |
| `ocr-regex-1` | `8` | `flag_recall` | 0.0% (0.0–27.8), 0/10 | 0.0% (0.0–27.8), 0/10 |
| `ocr-regex-1` | `overall` | `flag_recall` | 50.0% (29.9–70.1), 10/20 | 50.0% (29.9–70.1), 10/20 |
| `ocr-regex-1` | `overall` | `flag_precision` | 10.9% (6.0–18.9), 10/92 | 10.9% (6.0–18.9), 10/92 |
| `ocr-regex-1` | `1` | `over_flag_rate` | 1.3% (0.9–1.9), 25/1958 | 1.3% (0.9–1.9), 25/1958 |
| `ocr-regex-1` | `2` | `over_flag_rate` | 0.0% (0.0–2.9), 0/130 | 0.0% (0.0–2.9), 0/130 |

## Run-to-run variance

Folding on, over the union of the two runs' field rows on scanned documents. Outcome agreement is the same outcome class; exact agreement also needs the same confidence and matching values.

| Pipeline | Bucket | Outcome agreement | Exact agreement |
|---|---|---|---|
| `ocr-model` | `1` | 95.0% (93.9–95.9), 1860/1958 | 94.7% (93.7–95.6), 1855/1958 |
| `ocr-model` | `overall` | 95.3% (94.4–96.1), 2190/2298 | 95.0% (94.1–95.9), 2184/2298 |
| `vision` | `1` | 95.6% (94.6–96.4), 1872/1958 | 95.2% (94.2–96.1), 1865/1958 |
| `vision` | `overall` | 95.9% (95.0–96.7), 2204/2298 | 95.6% (94.6–96.3), 2196/2298 |

The second run minus the first, per promised cell:

| Pipeline | Bucket | Metric | Delta, folding on | Inside the first run's interval | Delta, folding off | Inside the first run's interval, folding off |
|---|---|---|---|---|---|---|
| `ocr-model` | `overall` | `field_accuracy` | -0.6 pts | yes | -0.6 pts | yes |
| `ocr-model` | `overall` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `overall` | `flag_precision` | +0.4 pts | yes | +0.4 pts | yes |
| `ocr-model` | `overall` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `overall` | `correct_of_declared` | -0.5 pts | yes | -0.5 pts | yes |
| `ocr-model` | `1` | `field_accuracy` | -0.6 pts | yes | -0.6 pts | yes |
| `ocr-model` | `1` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `1` | `over_flag_rate` | -0.1 pts | yes | -0.1 pts | yes |
| `ocr-model` | `1` | `correct_of_declared` | -0.5 pts | yes | -0.5 pts | yes |
| `ocr-model` | `2` | `field_accuracy` | -1.6 pts | yes | -1.6 pts | yes |
| `ocr-model` | `2` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `2` | `over_flag_rate` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `7` | `field_accuracy` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `7` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `7` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `8` | `field_accuracy` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `8` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `ocr-model` | `8` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `overall` | `field_accuracy` | +0.5 pts | yes | +0.5 pts | yes |
| `vision` | `overall` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `overall` | `flag_precision` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `overall` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `overall` | `correct_of_declared` | +0.6 pts | yes | +0.6 pts | yes |
| `vision` | `1` | `field_accuracy` | +0.6 pts | yes | +0.6 pts | yes |
| `vision` | `1` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `1` | `over_flag_rate` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `1` | `correct_of_declared` | +0.6 pts | yes | +0.6 pts | yes |
| `vision` | `2` | `field_accuracy` | +2.3 pts | yes | +2.3 pts | yes |
| `vision` | `2` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `2` | `over_flag_rate` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `7` | `field_accuracy` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `7` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `7` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `8` | `field_accuracy` | -2.4 pts | yes | -2.4 pts | yes |
| `vision` | `8` | `coverage` | +0.0 pts | yes | +0.0 pts | yes |
| `vision` | `8` | `flag_recall` | +0.0 pts | yes | +0.0 pts | yes |

Per-seed spread, overall and folding on, descriptive only (no interval, no verdict):

| Run | Metric | Lowest seed | Highest seed |
|---|---|---|---|
| `ocr-model-1` | `field_accuracy` | 93.7% | 96.8% |
| `ocr-model-1` | `coverage` | 99.1% | 100.0% |
| `ocr-model-1` | `correct_of_declared` | 89.6% | 93.8% |
| `ocr-model-2` | `field_accuracy` | 93.2% | 96.6% |
| `ocr-model-2` | `coverage` | 99.1% | 100.0% |
| `ocr-model-2` | `correct_of_declared` | 89.6% | 93.8% |
| `ocr-regex-1` | `field_accuracy` | 91.8% | 93.3% |
| `ocr-regex-1` | `coverage` | 100.0% | 100.0% |
| `ocr-regex-1` | `correct_of_declared` | 89.7% | 92.9% |
| `vision-1` | `field_accuracy` | 93.6% | 96.6% |
| `vision-1` | `coverage` | 100.0% | 100.0% |
| `vision-1` | `correct_of_declared` | 92.8% | 96.2% |
| `vision-2` | `field_accuracy` | 93.6% | 97.8% |
| `vision-2` | `coverage` | 100.0% | 100.0% |
| `vision-2` | `correct_of_declared` | 93.2% | 96.9% |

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
| `smoke` | $0.0699 |
| `test` | $33.2483 |
| `tuning` | $2.5324 |

| Run | USD |
|---|---|
| `fixture-ocr-model-1` | $1.1346 |
| `fixture-vision-1` | $1.3978 |
| `gt2-ocr-model-1` | $3.7052 |
| `gt2-ocr-model-2` | $3.7344 |
| `gt2-vision-1` | $4.6325 |
| `gt2-vision-2` | $4.5907 |
| `ocr-model-1` | $3.6733 |
| `ocr-model-2` | $3.7086 |
| `smoke` | $0.0699 |
| `vision-1` | $4.5811 |
| `vision-2` | $4.6223 |

Total $35.8506 over 1897 calls, 0 of them retried attempts. Tuning and smoke calls are in no per-1,000-pages figure.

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
- `calls.jsonl` `82dd315cd6664c7fc4ac6cf1a1d8a747eeb1da5fb88f821e539673de8e91b70c`; `timing.jsonl` `861b28459fe6ad2814562457415f1073a910631747ff77720a904df27a1e83ee`; `pricing.json` `4d4eaad47aaaeac76e80a361a8ee4cc6d23a4f34548d3948747e209ee68f9771`; `thresholds.json` `de28804139a78111c48e2dd80aadd9fec215d3306e0fc38e04823c77353bd5f2`
- `reconcile.py` `3d046f5ead0ee8cfc36b43a0cee8f363ae3cc28431633ac9769a8712d5561f9a`; `compare_ocr.py` `902920ed9bf3307a419e8978dd2ee520b1bb140cf294fc08a01386ebf78466d4`
- Model requested `claude-sonnet-5-5`, returned `claude-sonnet-5-5`
- Run `ocr-model-1` seed `31001`: `7fe39fba0889103cfd0104de07e4c705810ab403994cd4f922b18d60b9a46171`
- Run `ocr-model-1` seed `31002`: `80367db50b1ce2733275a9b212686eb8e2069b4ebddf4fe90a72edab18cfc20b`
- Run `ocr-model-1` seed `31003`: `e0b3726495f39cf851cd1fff586bd9e9d7c009d2fea474cbf3cec6f013498b99`
- Run `ocr-model-1` seed `31004`: `c426c4ec2e4a9e8a9e3ab1add1998c0d6e787d439fd853129483352bb973d18a`
- Run `ocr-model-1` seed `31005`: `68e49807c436ebb64ac3a277c08b4adf0040b85997efe9e1aef93fec8521c5ce`
- Run `ocr-model-1` seed `31006`: `ae8ffe64b6144c2050062c6b177a82658115a4525e79ff8f35112e988545e7f0`
- Run `ocr-model-1` seed `31008`: `f233e0d46a64fcb0c958c9f1422ffa4409aea764daad0de09cd7fd755ad8f4c2`
- Run `ocr-model-1` seed `31009`: `0f4701459f894fe4fd75d36395c1de45e78a9a068867042bc1fe4462711abec3`
- Run `ocr-model-1` seed `31010`: `7e82f9b0aaf42b98db849c2580fee04d573d97585bc330e50c5a9dc42583c8d3`
- Run `ocr-model-1` seed `31011`: `552f5398169bea2fb7e16bc24d6015e08b7843c93d8bcea60376edbb2c0fd32e`
- Run `ocr-model-2` seed `31001`: `efb109d718adc025fd8fe59d2cc5e10b64f3ba7393abae2befc231aebe2fc4ed`
- Run `ocr-model-2` seed `31002`: `0cd805a17719af8a125decdc1dafd11ee9d954cf406f4c0cc4af2ec60c96d3e4`
- Run `ocr-model-2` seed `31003`: `3bdd2dab447a8bfc956b7ef8e56c85fd8cf857aa7b150651d174b88074ca8041`
- Run `ocr-model-2` seed `31004`: `9484a0277ba8c84e8a6e5a45c5b996dd17d2990b9a4edfb77bf085bf3deede0f`
- Run `ocr-model-2` seed `31005`: `8ab7c18ba9380e4ac9bdbb29f389662c3f9d64ce306528ae98e51c6f37a5b944`
- Run `ocr-model-2` seed `31006`: `9991b6fc259496a990fca02efc51bd114a9b1842dabd8e6bf12e5893418166fd`
- Run `ocr-model-2` seed `31008`: `c41b04600517069cb3773ae8fc809f7befea619f73b0007f1daf00c3f2fbb9b4`
- Run `ocr-model-2` seed `31009`: `a5caeea410739f32e24540601267ce0aaf368dd7d7373ff0012155953471b39a`
- Run `ocr-model-2` seed `31010`: `3a5ea66ef1e82e9ad72a48eb23ba495ba2a710139f440d6ac7dca840844a87e0`
- Run `ocr-model-2` seed `31011`: `0211d9325fb8cd21bcb9859390949aa4951d5b21b14f7086562b5867de677749`
- Run `ocr-regex-1` seed `31001`: `65c6c1db1cf66817183ec3267269e7adcdc4b147406288deb55c35a9a590d0dd`
- Run `ocr-regex-1` seed `31002`: `761f61b244d80693f2e217e9fac45acd8b0dfc42d9cbfc544d4aa41921de2750`
- Run `ocr-regex-1` seed `31003`: `6b2c1faa046b9dc3f92b11ed51a6db5319098418ea8bb5d446eaffb6d2e5cc6f`
- Run `ocr-regex-1` seed `31004`: `72057f0436aa70db7fcc8257cc48e806ebcd41c3b5c86ef700bade08577688a9`
- Run `ocr-regex-1` seed `31005`: `8bdcce294daca051f3bb4cdf40f0c90555c617e1f2849b595fdfa42c635ec12c`
- Run `ocr-regex-1` seed `31006`: `e98f556316f571aeb10656b3c235b4ad7437987c934fab1bd2d116a75922bfb5`
- Run `ocr-regex-1` seed `31008`: `e1c74f066b1a404ad5a1d4585a8dee49af8e672b57358feb1c34f40bdaaf4b3b`
- Run `ocr-regex-1` seed `31009`: `45ba8b4598eb91552ff9200abdad758dff95b99776807b2261408b771e219912`
- Run `ocr-regex-1` seed `31010`: `6600cc619b5da370423c25dcaec3487f854c326597917b379efd9afa6f5d4b37`
- Run `ocr-regex-1` seed `31011`: `3380f032ed4a2ce105f840133c01bcbac5ffe1387e7e2ff2b68db8289b1af710`
- Run `vision-1` seed `31001`: `d9572837bf8ae46a043af5130838a2e75e1cea605951a54b20d1b4fed3bfe4e5`
- Run `vision-1` seed `31002`: `32251f01268ff26f34b4c22211a2e16558339973580427d16ee115ab2b2dae28`
- Run `vision-1` seed `31003`: `24e813ef74cd3181942d359cc81e9704520ff3dded8ab29ed42b378303fd5de4`
- Run `vision-1` seed `31004`: `0e4822cf358af4c301142e14e9b4ab9539566cf8b8ac58899d001fd90ab5f607`
- Run `vision-1` seed `31005`: `c43707ad213bf8d43bac875b9a17082dfa8a1651654885c0e36ce8a39e954c28`
- Run `vision-1` seed `31006`: `a82cdb094f3c90a7946537e6bf228e7d322238ed718133e75fbcf9a375e05a5f`
- Run `vision-1` seed `31008`: `d835d7b9682e3ee63385b17b824e4ee073a081936fcfb916c70985675ab8244e`
- Run `vision-1` seed `31009`: `ad3ade60d71cb3032f609f92d14affbc0783bc1232972679ff3c7e8d41103c2b`
- Run `vision-1` seed `31010`: `83b020dc7e53d25f952477e865d18f38477ede87fd508997c275dde8b3478839`
- Run `vision-1` seed `31011`: `136e0ef4afbae51cd6bd930cdb2923e90b80034994a0def28f51428b34178c1a`
- Run `vision-2` seed `31001`: `187b2e47f995c8b559a65c148fc44072c61b4feec2380abfb411ce733fe0b989`
- Run `vision-2` seed `31002`: `5a0bc721796361b98fb0899d8c72752125c7c315b17f7069e51eda9c0ef61424`
- Run `vision-2` seed `31003`: `80c18e1de8f7c5945181ce460c8642da93dfa2f3cf55b14af220aa73b324f6eb`
- Run `vision-2` seed `31004`: `30ce0bbfb7525eabf04036110559b9b3cd1e8b635856e5e9260b42039294542f`
- Run `vision-2` seed `31005`: `6325e3f86250a3aa11e9ef89d9fbebbc51f2165b345ca1e37bc8094a24f2efc8`
- Run `vision-2` seed `31006`: `de42d152b2ccf3eaf7ac6d7f0cb7bbee028c7518460077ba2574dc887db52c58`
- Run `vision-2` seed `31008`: `fb017db1ea0c4ff6f209a2e50b1039ec946efcbeee7ae49d73740473d41b3de6`
- Run `vision-2` seed `31009`: `bf93951bc8b3a82d6fcbb008fb64f8c6c0a71c3ec52e12c6e9e35494b2367f82`
- Run `vision-2` seed `31010`: `ff0f96e81593614ea2328b67c85360083676a7adf1bd836eb8c60938e864d77f`
- Run `vision-2` seed `31011`: `5eac769df59440e82bd93a1112af75a236910678892b1bf68dd0b96169d05b6b`
