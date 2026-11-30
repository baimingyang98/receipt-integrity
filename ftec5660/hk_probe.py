"""Measure field availability locally on the seven original archived HK receipts."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import copyfile

from image_reader import read_images

if __name__ == "__main__":
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("receipt_folder", type=Path)
    spec = options.parse_args()
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for i in range(1, 8):
            name = f"receipt{i}.jpg"
            copyfile(spec.receipt_folder / name, stage / name)
        docs = read_images(stage, repair_labels=False)
    summary = {"samples":len(docs), "merchant":sum(bool(d.merchant) for d in docs),
               "date":sum(bool(d.date) for d in docs), "number":sum(bool(d.number) for d in docs),
               "total":sum(bool(d.total) for d in docs),
               "complete_key_and_total":sum(bool(d.key and d.total) for d in docs)}
    print(json.dumps(summary, indent=2))
