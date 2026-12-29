"""Compare on KDPII (Korean chat written by people, CC BY 4.0). It shows false alarms in everyday chat, not finance documents.

Data: https://zenodo.org/records/10968609
"""
import argparse
import json

from k_pii_bench import GOLD, TYPES, load_tools, prf, score

MAP = {"PS_NAME": "PERSON", "QT_RESIDENT_NUMBER": "KR_RRN", "QT_MOBILE": "KR_PHONE_NUMBER", "QT_PHONE": "KR_PHONE_NUMBER",
       "TMI_EMAIL": "EMAIL_ADDRESS", "QT_ACCOUNT_NUMBER": "KR_BANK_ACCOUNT", "QT_CARD_NUMBER": "CREDIT_CARD",
       "QT_DRIVER_NUMBER": "KR_DRIVER_LICENSE", "QT_PASSPORT_NUMBER": "KR_PASSPORT", "LC_ADDRESS": "KR_LOCATION"}

ap = argparse.ArgumentParser()
ap.add_argument("data")
ap.add_argument("--errors", type=int, default=0)
ap.add_argument("--tools", nargs="*", default=["finpii", "ko-pii", "maskingtape"])
a = ap.parse_args()
with open(a.data, encoding="utf-8") as f:
    rows = [{"text": r["sentence"], "entities": [
        {"type": MAP.get(p["label"], p["label"]), "start": p["begin"], "end": p["end"]} for p in r["PII_set"]]} for r in json.load(f)]
print(f"{len(rows)} sentences")
for name, tool in load_tools(a.tools).items():
    seen = {}

    def show(kind, span, text):
        seen[kind, span[0]] = seen.get((kind, span[0]), 0) + 1
        if seen[kind, span[0]] <= a.errors:
            print(f"  {kind} {span[0]}: {text[max(0, span[1]-20):span[1]]!r} >>{text[span[1]:span[2]]}<< {text[span[2]:span[2]+15]!r}")
    tp, fp, fn, took, _ = score(tool, rows, show if a.errors and "suspected" not in name else None)
    print(f"\n{name}  ({took / len(rows) * 1000:.2f} ms/sentence)")
    for t in TYPES:
        if t == "BIRTH_DATE":
            continue  # KDPII also marks dates without a year, so the standard differs
        p, r, f1 = prf(tp[t], fp[t], fn[t])
        print(f"  {t:15} P {p:.3f}  R {r:.3f}  F1 {f1:.3f}  ({tp[t] + fn[t]} answers, {fp[t]} false alarms)")
