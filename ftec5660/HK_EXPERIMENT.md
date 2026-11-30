# Hong Kong receipt screening with local OCR and vision

[OCR](https://tesseract-ocr.github.io/) converts visible text in an image to machine-readable text. Tesseract is an open-source OCR engine. The Hong Kong profile reads with English and Traditional Chinese. For unresolved core fields, it can retry OCR on a higher-contrast image. An optional visual language model reads only the fields that remain unresolved. It copies candidate values and supporting snippets for the clerk.

## Use the intake profile

The default course demo still uses the original synthetic template. Set the intake profile to `hong-kong` for archival photos and install the `eng` and `chi_tra` language files. The workflow can use local OCR alone:

```sh
python project.py run --db review.sqlite --month 2026-11 --claims claims.xlsx \
  --receipts images --policy policy.json --out november.json --ocr-profile hong-kong
```

Pass `--tessdata-dir /path/to/tessdata` if the language files are in a custom folder. The only currency supported by the claim comparison is HKD. The photo parser and model are limited to the transaction date, final paid total and printed receipt identifier for this evaluation. Merchant extraction from OCR is best-effort. The existing arithmetic checks require their corresponding printed fields. Any model proposal forces manual review in the normal batch report.

### Local vision

The experiment runs [Qwen3-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct) with [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md) on a CPU. Use the [Qwen GGUF release](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/tree/52d6c8ffea26cc873ac5ad116f8631268d7eb503), CPU-only llama.cpp b12858 or compatible later build, `Qwen3VL-2B-Instruct-Q4_K_M.gguf` and `mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf`.

```sh
llama-server --host 127.0.0.1 --port 8767 \
  -m Qwen3VL-2B-Instruct-Q4_K_M.gguf --mmproj mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf \
  -ngl 0 --no-mmproj-offload -t 2 -tb 2 -c 3072 -np 1 --image-max-tokens 1024 \
  --reasoning off --no-webui
```

The application sends images to this local process. Add `--vision-provider local` to the batch command above. An unavailable local model leaves the evidence unresolved.

### Hosted vision

[DeepSeek Vision](https://api-docs.deepseek.com/guides/vision/) documents image input on `deepseek-flash`. The optional `--vision-provider deepseek` sends the input images to that service and reads `DEEPSEEK_API_KEY` from the local process environment. Use photos that you're authorized to share with the provider. The hosted path has mock tests. The experiment below uses the local model.

## Evaluation and reproduction

The [protocol](HK_EXPERIMENT_PROTOCOL.md) uses the first three photos for OCR development and four photos for the holdout. The holdout has four visible totals and two visible transaction dates and receipt identifiers. A missing footer contributes to false-fill or abstention counts. Eligibility for all-field accuracy requires all three fields to be present.

Use a locally stored annotation JSON of the form below. The values in this example are synthetic.

```json
{"records":{"example.jpg":{"split":"holdout","total":"42.10","date":"2026-11-21","receipt_number":"000123"}}}
```

```sh
python hk_evaluate.py --images /path/to/images --gold /path/to/gold.json \
  --tessdata-dir /path/to/tessdata --provider local --out evaluation-hk.json
```

The output contains aggregate counts. Individual labels and predictions are private. Run `python -m unittest -v` from this directory to check OCR parsing, the model adapters and review routing.

## Holdout results

| Workflow | Paid total | Date | Receipt number | All three when printed | Human review |
|---|---:|---:|---:|---:|---:|
| Original course OCR | 0/4 | 0/2 | 0/2 | 0/2 | 4/4 |
| Bilingual Hong Kong OCR | 2/4 | 1/2 | 0/2 | 0/2 | 4/4 |
| Bilingual OCR with retry | 2/4 | 1/2 | 0/2 | 0/2 | 4/4 |
| Adaptive OCR with local Qwen3-VL | 4/4 | 1/2 | 0/2 | 0/2 | 4/4 |

The model ran on 4/4 holdout photos with a median additional call time of 27.9 seconds on this two-thread CPU. It proposed 5 fields, of which 2 matched the gold labels. The combined workflow produced 2 wrong nonempty values on visible fields and filled 1 field that was absent. The full [aggregate JSON](evaluation/hong_kong/results.json) includes missing and blank counts, the development split and elapsed time.

Four held-out photos, with two eligible for all-field accuracy, support a feasibility comparison. This evaluation does not estimate population accuracy, fraud detection or clerk-time savings. Model proposals remain in the review queue.
