# Hong Kong receipts with paid-total fallback

The targeted bilingual OCR reads the footer for the date and printed receipt number, and keeps any paid amount it can extract. When the paid amount is unresolved, the workflow sends one full image to `deepseek-flash` and requests only the final paid amount. A unique local date, receipt number or paid total takes precedence. Every model-proposed amount is flagged for a clerk to verify, including proposals with missing printed evidence. The claim matching, duplicate, arithmetic and policy checks remain separate audit signals.

## Run the comparison

Use the [Colab notebook](https://colab.research.google.com/github/baimingyang98/receipt-integrity/blob/ftec5660-expense-review/ftec5660/notebooks/hk_receipt_accuracy.ipynb). For the previously labeled receipts choose `DATASET = "archival_labels"` and upload the private CSV when prompted. Set `RUN_HYBRID = True`, `RUN_HOSTED = False` and `MAX_DEEPSEEK_REQUESTS = 3`. Enable Colab access to the `DEEPSEEK_API_KEY` secret. The notebook performs local OCR and checks the exact planned request count before any API call.

The old full-image arm requests all fields from Flash on every receipt. The hybrid arm asks for the paid total alone on eligible receipts, so its accuracy and usage were evaluated separately. Compare visible totals and correct three-field records, the number of model proposals sent to a clerk, and provider calls and tokens. Changing the prompt scope can change OCR accuracy or token usage even on the same image.

For the batch application, choose the same route with:

```sh
python project.py run --db review.sqlite --month 2026-11 --claims claims.xlsx \
  --receipts images --policy policy.json --out november.json --ocr-profile hong-kong \
  --hk-strategy amount-fallback --vision-provider deepseek
```

The default application and notebook routes retain their existing behavior. The notebook additionally has a request cap for experiments. Use only images you are authorized to send when enabling a hosted provider.

## Live Colab result

The user ran the paid-total fallback on seven previously examined Hong Kong photos. Four photos showed all three scored fields. OCR supplied four totals and routed three photos to Flash. The model calls completed without errors, and the workflow flagged all three proposed amounts for clerk verification.

| Method | Paid total | Date | Receipt number | All three correct when visible | API requests |
|---|---:|---:|---:|---:|---:|
| Bilingual OCR | 4/7 | 3/4 | 1/4 | 0/4 | 0 |
| OCR with footer re-read | 4/7 | 4/4 | 4/4 | 3/4 | 0 |
| Footer OCR with Flash fallback | 7/7 | 4/4 | 4/4 | 4/4 | 3 |

The hybrid run used 3,845 tokens and reported 71.88 seconds of machine processing. A separate earlier Colab run requested all fields from Flash on all seven images. It also read 7/7 totals and used seven calls and 9,767 tokens. This is a descriptive comparison on reused photos across runs with different prompts and cache conditions. The earlier always-Flash run scored paid totals only. The new run contributes field accuracy and observed request counts. It provides no clerk-time measurement.

[Aggregate live result](evaluation/hong_kong/hybrid_user_colab.json) · [Preflight and mocked-request verification](evaluation/hong_kong/hybrid_preflight.json).

## Measure the Planning Form's time target

Machine latency and API calls describe the pipeline. The time target concerns the clerk's work. In the course synthetic batch, 125/240 rows entered review. In a scenario where manual checking averages 40 seconds per row, reviewing those 125 rows at the same pace takes 5,000 seconds before setup or other work. Half of the 9,600-second baseline would be 4,800 seconds. With zero time spent on routine rows, the exception review would have to average at most 38.4 seconds. These are scenario calculations using the Planning Form assumption and the seeded batch composition.

The [paired pilot kit](timing_pilot/) generates two matched synthetic batches with 18 claims each, a machine-assisted review page and a scorer for recorded decisions and timing.

For the timed comparison:

1. Create two comparable batches of distinct receipts with similar ranges of copy errors, single-field edits, duplicates, policy exceptions and clean claims. Remove rows already encountered by reviewers. Fix the labels and batch assignments before timing.
2. Ask each reviewer to complete one manual and one assisted batch. Give both methods the same claim form, source images, rules and history. Counterbalance batch assignment and order across reviewers. Start timing at the same intake point and finish when every row has a disposition. Record elapsed time and active review time separately, including time spent correcting model suggestions.
3. Log exact decisions and reasons per row. Compare elapsed minutes per batch, active seconds per receipt, missed violations and false flags. Report the paired difference for each reviewer and the median. A speed gain that comes with missed violations should be visible in the results.
4. Use a case identifier and reviewer pseudonym. Retain identifiable source material separately. Report results from one reviewer or a tiny group as a pilot. The current release has no measured clerk-time result.

A minimal timing sheet uses `reviewer_id,order,batch_id,method,elapsed_seconds,active_seconds,receipts,missed_violations,false_flags`. Record the display settings and what counts as a pause before the first timing run.
