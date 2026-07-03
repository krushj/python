#!/usr/bin/env bash
# Memory-isolated eval driver: run each extractor in its OWN process (so only one
# model is resident at a time — safe on RAM-tight machines), then score all cached
# outputs together in a light final pass.
#
#   extraction_evals/run_eval.sh                         # default 5 extractors
#   extraction_evals/run_eval.sh docling unstructured    # a subset
set -euo pipefail
cd "$(dirname "$0")/.."                       # repo root
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"   # poppler/tesseract for hi_res
PY=.venv/bin/python
RAW="extraction_evals/results/raw_cache"

EXTRACTORS=("$@")
if [ ${#EXTRACTORS[@]} -eq 0 ]; then
  EXTRACTORS=(docling docling_visual unstructured unstructured_hires llamaparse llamaparse_fast)
fi

rm -rf "$RAW"; mkdir -p "$RAW"
for ex in "${EXTRACTORS[@]}"; do
  echo "### extract: $ex ###"
  $PY extraction_evals/main.py --extract-only --raw-dir "$RAW" --extractors "$ex"
done

echo "### score ###"
$PY extraction_evals/main.py --score-only --raw-dir "$RAW" --pseudo-ref on
