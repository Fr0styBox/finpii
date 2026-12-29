"""Split the Gretel finance documents into development and test sets.

Data: https://huggingface.co/datasets/gretelai/synthetic_pii_finance_multilingual (Apache-2.0)
Each file of this data set is split differently, so the same document appears in several files. Every document seen while writing rules goes into
the development set, and 12,000 English documents never seen before make up the test set.

  uv run --with pyarrow python benchmarks/prepare_gretel.py default_train.parquet default_test.parquet English_train.parquet OUTPUT_FOLDER
"""
import json
import random
import sys
from pathlib import Path

import pyarrow.parquet as pq


# Types used in countries.py. Only those that several tools support are scored.
KIND = {"name": "NAME", "first_name": "NAME", "last_name": "NAME", "email": "EMAIL", "phone_number": "PHONE", "street_address": "ADDRESS", "ssn": "NATIONAL_ID",
        "credit_card_number": "CARD", "iban": "ACCOUNT", "bban": "ACCOUNT", "date_of_birth": "BIRTH_DATE", "passport_number": "PASSPORT",
        "driver_license_number": "DRIVER_LICENSE", "ipv4": "IP", "ipv6": "IP"}


def kind(text, s):
    """Placeholders such as '[Phone Number]' and numbers without digits are not real values, so they are not scored."""
    k, value = KIND.get(s["label"]), text[s["start"]:s["end"]]
    return None if not value or s["end"] > len(text) or "[" in value or k not in ("NAME", "ADDRESS", "EMAIL") and not any(c.isdigit() for c in value) else k


def english(path):
    rows = [{"text": r["generated_text"], "spans": json.loads(r["pii_spans"])} for r in pq.read_table(path).to_pylist() if r["language"] == "English"]
    for r in rows:
        for s in r["spans"]:
            s["kind"] = kind(r["text"], s)
    return rows


def sample(rows, seed):
    rows = list(rows)
    random.Random(seed).shuffle(rows)
    return {r["text"] for r in rows[:3000]}


train, test, extra = map(english, sys.argv[1:4])
seen = sample(train, 0) | sample(extra, 0) | sample(train, 7)  # documents seen while writing rules, up to the previous version
old_test = {r["text"] for r in test}                            # documents used to score the previous version
every = list({r["text"]: r for r in train + test + extra}.values())
fresh = [r for r in every if r["text"] not in seen and r["text"] not in old_test]
random.Random(20261228).shuffle(fresh)
out = Path(sys.argv[4])
for name, rows in (("en_test.json", fresh[:12000]), ("en_dev.json", [r for r in every if r["text"] in seen and r["text"] not in old_test] + fresh[12000:])):
    (out / name).write_text(json.dumps(rows), encoding="utf-8")
    print(name, len(rows))
