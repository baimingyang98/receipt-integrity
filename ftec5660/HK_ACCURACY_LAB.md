# Improving Hong Kong receipt reading

[Open the Colab notebook](https://colab.research.google.com/github/baimingyang98/receipt-integrity/blob/ftec5660-expense-review/ftec5660/notebooks/hk_receipt_accuracy.ipynb). It defaults to an offline OCR experiment on six synthetic photos. The seven existing archival photos use their public paid totals in `archival_totals`. In `archival_labels`, upload the separately supplied private label CSV to score the visible dates and receipt numbers as well. The notebook loads the seven photos from the existing repository. No ZIP is needed. Use `archival_annotate` to label dates and receipt numbers from the displayed photos inside Colab without uploading a file. A ZIP with a [manifest](notebooks/receipt_manifest_template.csv) enables a fresh three-field test. Colab hosts the notebook. Hosted DeepSeek is a separate opt-in.

## Errors observed

The earlier local vision model suggested eight values across seven archival images. Two were correct, three were incorrect on visible fields and three filled fields that the photo did not show. Observed substitutions included previous Octopus top-up dates for purchase dates, a payment terminal ID for a receipt number and a pre-rounding subtotal for the amount paid.

Three photos lacked the necessary footer. Readability and field visibility therefore need different controls. Resizing and cropping address lost pixels or dense layouts. Requiring a printed role label or a supported receipt-footer pattern addresses confusing a visible number with the wrong field. Source evidence and human review address unresolved cases.

## Exploratory offline improvement

A targeted Tesseract reader retries the lower part and then the footer with image enhancement and a different text segmentation mode. The receipt-number candidate has to be tied to an explicit ticket cue, an already observed sale date, or a marked footer row with both a date and time. Dates and IDs that conflict or lack sufficient evidence stay blank.

On the same **seven already seen photos**, paid total stayed at **4/7**, transaction date improved **3/4 to 4/4**, and receipt number improved **1/4 to 4/4**. Exact extraction of all three fields improved **0/4 to 3/4** among the four with all three visible. Neither OCR arm filled an absent date or number on this archive. The data informed the local parser, so this is an exploratory result. [Aggregate result](evaluation/hong_kong/ocr_zone_exploratory.json). Use a fresh test set to measure generalization.

## Paid-total fallback

The [hybrid route](HK_HYBRID.md) keeps the useful date and receipt number from local footer OCR and calls Flash only for an unresolved paid total. On the same seven archived photos, a user-run Colab evaluation read 7/7 paid totals and all three scored fields on 4/4 eligible receipts with three live API requests. The model amounts remained provisional.

## What to compare next

| Arm | What it measures |
|---|---|
| Bilingual OCR | Baseline on the same photos |
| OCR with targeted footer re-read | Added evidence from local preprocessing and role-aware extraction |
| DeepSeek whole image | One hosted vision request per photo |
| DeepSeek with two overlapping zones | One hosted request per photo, with image tokens counted for each zone |
| Whole/zone agreement, with and without independent OCR agreement | Coverage lost and wrong complete records filtered by stronger evidence |

The two DeepSeek arms use the same settings and field instructions. The notebook reports the requested model and the model identifier returned by the API, when available. Fixed crops cover the full photo so the comparison does not use gold labels to locate fields. The value-agreement row measures just agreement between normalized predictions. Source excerpts must match the field and its semantic cue for the stricter agreement arm. A zero in that row can reflect abstentions even when both model arms read the same totals correctly. The notebook reports separate counts for missing excerpts, unrecognized roles, excluded contexts, excerpts that omit the normalized value, and OCR disagreement. An amount candidate still needs review when its printed evidence remains unresolved. A proposed value is evidence for a clerk, and it never authorizes payment. Measure each arm's exact visible-field rate, wrong values, missing-field fills, paired count changes, review candidates and request cost. Check that totals are paid values after rounding. Group repeated scans by physical receipt and choose one photo per receipt for the test.

A practical pilot is 20–30 development receipts, then 80–120 fresh receipts across merchants and layouts, with a second reader resolving disagreements over visibility and printed meaning. The cost cap in Colab starts at 24 requests. Increase it explicitly for a larger test, or run a representative subset selected before seeing model results.

Compare the DeepSeek vision options first if testing cloud models. If they still confuse field roles, a document OCR tool with word boxes can help analyze where candidates appeared. [DeepSeek Vision](https://api-docs.deepseek.com/guides/vision/) · [DeepSeek OCR](https://api-docs.deepseek.com/guides/ocr/) · [PaddleOCR PP-OCR pipeline](https://www.paddleocr.ai/latest/en/version3.x/pipeline_usage/OCR.html)

## Run the offline lab on your own computer

Install Tesseract with English and Traditional Chinese and the Python dependencies in this directory. From the `ftec5660` directory replace `/path/to/dataset` with a directory containing `manifest.csv` and `images/`.

```python
from pathlib import Path
from hk_accuracy_lab import read_manifest, run
from hk_zone_ocr import scan_zone_ocr

root = Path("/path/to/dataset")
run(root, read_manifest(root, "test"), Path("hk-private/report"), zone_ocr=scan_zone_ocr)
```

Pass `tessdata_dir=Path("/path/to/tessdata")` to `run` if the language files are in a custom directory. The reports are aggregate counts and masked per-field outcomes. Secure your source images and manifest separately. The hosted provider path was checked with mocked HTTP requests. Run it with your Colab secret to measure its real output.
