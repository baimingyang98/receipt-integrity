# A Second Reader for Staff Expense Receipts

FTEC5660 course project. The workflow helps accounts staff review expense claims before reimbursement. It imports an Excel or CSV claim sheet, reads a folder of receipt images or a supplied JSON transcription, then checks claim amounts and dates, receipt arithmetic, duplicates and category limits. The report shows the exception and its evidence. A clerk can record the outcome in the local SQLite register.

The course code retains the versions of `receipt.py` and `money.py` from [the ICBC Cup benchmark revision](https://github.com/baimingyang98/receipt-integrity/tree/be872ff/src) so the evaluated arithmetic rules stay reproducible. `image_reader.py` uses local Tesseract OCR for the example layout.

## Run the demo

Install Python 3.10+ and Tesseract with English language data. Ensure `tesseract` is on your PATH. From the repository root, run:

```sh
cd ftec5660
python -m pip install -r requirements.txt
python demo_run.py
python -m unittest -v
```

The script creates a temporary output directory. Open the `november.html` path printed in the terminal. Try `NOV-02` for the HK$20.00 arithmetic discrepancy, `NOV-03` for a prior paid claim, and `NOV-04` for a policy limit. The demo reads the bundled synthetic Excel file and PNGs and writes a local audit register.

### Import a batch

```sh
python project.py run --db review.sqlite --month 2026-11 --claims claims.xlsx --receipts images --policy policy.json --out november.json
```

The active sheet or CSV needs `claim_id`, `category`, `date` and `amount`. An optional `receipt_ref` matches an image's filename without its extension. Without a reference, the workflow can match a unique combination of `merchant`, date and amount. The [example policy](examples/policy.json) maps categories to HKD limits. `python project.py --help` lists the commands for recording a clerk's disposition and exporting a saved run.

## Hong Kong receipt follow-up

[Open the receipt-accuracy Colab and follow-up design](HK_ACCURACY_LAB.md). [Read the real-receipt experiment and setup instructions](HK_EXPERIMENT.md). The HK intake profile can retry local bilingual OCR and optionally call a local Qwen3-VL model for unresolved fields. The workflow keeps model-supplied fields in the clerk’s review queue. The hosted DeepSeek adapter is an explicit alternative.

## Reproduce the experiment

The [protocol](PROTOCOL.txt) specifies a 240-claim synthetic batch. The [follow-up protocol](REPAIR_PROTOCOL.txt) specifies the OCR label fix and a fresh batch. The [evaluation directory](evaluation/) contains results, labels and per-claim outcomes. Use Tesseract with English OCR and DejaVu Sans Mono to reproduce the image conditions.

```sh
python benchmark.py --out dev-5660 --seed 5660 --legacy-item-labels
python benchmark.py --out heldout-legacy --seed 20261129 --legacy-item-labels
python benchmark.py --out heldout-revised --seed 20261129
```

On the fresh synthetic batch, the full workflow detected **40/40** single-amount edits. After the OCR row-label fix, clean claims routed to review decreased from **16/120** to **5/120**. **125/240** claims went to the review queue with the revised workflow. The confidence interval for 5/120 was **1.8–9.4%** (95% Wilson).

The synthetic receipts use one layout. The archival Hong Kong probe extracted the complete matching fields from **0/7** images with the tested parser. Coordinated edits can leave the arithmetic consistent. Clerk time savings still require a timed study.
