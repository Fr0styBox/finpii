"""Build development and test sets from US, UK and Singapore documents. Each test set has 10,000 documents.

Data
  US             https://huggingface.co/datasets/nvidia/Nemotron-PII (CC BY 4.0): documents in data/train and data/test with locale us
  UK, Singapore  https://huggingface.co/datasets/ai4privacy/pii-masking-openpii-1.5m (CC BY 4.0): English documents with region GB or SG

National IDs in OpenPII are random characters in no valid format, so they are replaced with made-up numbers that pass the check digit. Everything else stays.
  UK SOCIALNUM → NINO,  Singapore IDCARDNUM, SOCIALNUM, TAXNUM → NRIC/FIN
Documents with the same sentences and different values go into only one of the two sets.

  uv run --with pyarrow python benchmarks/prepare_countries.py nemotron_train.parquet nemotron_test.parquet openpii.jsonl OUTPUT_FOLDER
openpii.jsonl has one {"region", "text", "spans"} per line (source_text and privacy_mask in the original).
"""
import ast
import json
import random
import sys
from pathlib import Path

import pyarrow.parquet as pq

SIZE, DEV = 10_000, 3_000
US = {"first_name": "NAME", "last_name": "NAME", "email": "EMAIL", "phone_number": "PHONE", "fax_number": "PHONE", "street_address": "ADDRESS",
      "ssn": "NATIONAL_ID", "tax_id": "NATIONAL_ID", "credit_debit_card": "CARD", "account_number": "ACCOUNT", "date_of_birth": "BIRTH_DATE", "ipv4": "IP", "ipv6": "IP"}
PII = {"GIVENNAME": "NAME", "SURNAME": "NAME", "EMAIL": "EMAIL", "TELEPHONENUM": "PHONE", "STREET": "ADDRESS", "ZIPCODE": "ADDRESS", "CREDITCARDNUMBER": "CARD",
       "PASSPORTNUM": "PASSPORT", "DRIVERLICENSENUM": "DRIVER_LICENSE"}
rnd = random.Random(20261228)


def nric(_):
    p, d = rnd.choice("STFG"), [rnd.randrange(10) for _ in range(7)]
    n = sum(a * b for a, b in zip(d, (2, 7, 6, 5, 4, 3, 2))) + (4 if p in "TG" else 0)
    return p + "".join(map(str, d)) + ("JZIHGFEDCBA" if p in "ST" else "XWUTRQPNMLK")[n % 11]


def nino(_):
    a = rnd.choice("ABCEGHJKLMNPRSTWXYZ") + rnd.choice("ABCEGHJKLMNPRSTWXYZ")
    if a in ("BG", "GB", "NK", "KN", "NT", "TN", "ZZ"):
        return nino(_)
    d = f"{rnd.randrange(10**6):06d}"
    return rnd.choice((f"{a}{d}", f"{a} {d[:2]} {d[2:4]} {d[4:]} ")) + rnd.choice("ABCD")


FAKE = {"GB": {"SOCIALNUM": nino}, "SG": dict.fromkeys(("IDCARDNUM", "SOCIALNUM", "TAXNUM"), nric)}


def openpii(row):
    text, out, at, spans, shape = row["text"], "", 0, [], ""
    for s in sorted(row["spans"], key=lambda s: s["start"]):
        if s["start"] < at:
            return None
        a, b = s["start"], s["end"]
        while b > a and text[b - 1].isspace():
            b -= 1
        out += text[at:a]
        shape += text[at:a] + f"[{s['label']}]"
        value = FAKE[row["region"]][s["label"]](0) if s["label"] in FAKE[row["region"]] else text[a:b]
        kind = "NATIONAL_ID" if s["label"] in FAKE[row["region"]] else PII.get(s["label"])
        spans.append({"start": len(out), "end": len(out) + len(value), "kind": kind, "label": s["label"]})
        out, at = out + value, b
    return {"text": out + text[at:], "spans": spans, "shape": shape + text[at:]}


def nemotron(path):
    for r in pq.read_table(path, columns=["locale", "text", "spans"]).to_pylist():
        if r["locale"] == "us":
            spans = [{"start": s["start"], "end": s["end"], "kind": US.get(s["label"]), "label": s["label"]} for s in ast.literal_eval(r["spans"])]
            yield {"text": r["text"], "spans": spans}


def save(name, rows):
    (out / name).write_text(json.dumps(rows), encoding="utf-8")
    print(name, len(rows), "documents", sum(s["kind"] is not None for r in rows for s in r["spans"]), "answers")


if __name__ == "__main__":
    out = Path(sys.argv[4])
    dev, test = list(nemotron(sys.argv[1])), list(nemotron(sys.argv[2]))
    seen = {r["text"] for r in dev}
    test = [r for r in test if r["text"] not in seen]
    rnd.shuffle(dev), rnd.shuffle(test)
    save("us_dev.json", dev[:DEV]), save("us_test.json", test[:SIZE])
    with open(sys.argv[3], encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    for region, name in (("GB", "uk"), ("SG", "sg")):
        docs = [d for d in map(openpii, (r for r in rows if r["region"] == region)) if d]
        shapes = sorted({d["shape"] for d in docs})
        rnd.shuffle(shapes)
        held = set(shapes[len(shapes) // 4:])
        rnd.shuffle(docs)
        save(f"{name}_dev.json", [d for d in docs if d["shape"] not in held][:DEV])
        save(f"{name}_test.json", [d for d in docs if d["shape"] in held][:SIZE])
        print(region, "documents", len(docs), "sentence templates", len(shapes))
