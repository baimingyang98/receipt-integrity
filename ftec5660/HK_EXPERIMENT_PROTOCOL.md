# Real Hong Kong receipt screening experiment

Protocol written before scoring held-out images. The target is field recovery and evidence routing for real receipt photos. This experiment does not estimate alteration detection or clerk time.

Development set: receipt1–3 from the original repository. Holdout: receipt4–7. Gold amounts come from the archival post-rounding paid values. Dates, ticket identifiers and merchants were visually annotated by an independent reader. Missing or cropped fields remain null. Keep the photos and individual labels local.

Compare four workflows on the same holdout. The original English template OCR uses the published course reader. The Hong Kong OCR workflow uses layout cues and English plus Traditional Chinese. The adaptive OCR workflow retries unresolved evidence with an enhanced view. The routed model workflow calls a local visual language model once per unresolved receipt to re-read requested fields. Present the adaptive OCR and routed model as distinct alternatives even if their results tie.

The core fields are printed paid total, transaction date and receipt number. Score exact matches among actually printed fields. Normalize only case, spacing and presentation separators for receipt numbers and use unambiguous ISO dates. Count wrong populated fields, missing predictions and false fills when the field is absent. Merchant is supplementary, given visible brand coverage and name variations. For receipt-level completeness require the three core fields and count only eligible photos. Model-filled candidates enter the human review queue. Count such candidates in proposed field recovery, with the verification status reported separately. Model responses carry snippets for the reviewer. These snippets come from the same model and are not an independent check.

Keep OCR values that have a unique printed candidate. A missing or conflicting field triggers another tool. The model only fills requested fields and cannot overwrite an OCR value. A missing response, unsupported candidate or multiple competing values remain unresolved. The model reads only, without deriving amounts from arithmetic or using claim data. The original audit rules and clerk's decision authority are unchanged.

Report local model call count, failed or rejected responses and wall-clock latency with environment details. Original images, strings, hashes and individual predictions stay private. Any reviewed benchmark revision or tuning after seeing the holdout must be identified as post-hoc.
