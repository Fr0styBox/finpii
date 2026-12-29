"""Compare rules alone with rules plus an AI model on chat written by people (KDPII, in Korean).

Data: https://zenodo.org/records/10968609 (CC BY 4.0). Every 20 sentences form one document.
An overlapping find of the same kind counts as right; one that overlaps no answer counts as a false alarm.

  python benchmarks/chat_llm.py test.json --llm ollama/qwen3.5:9b --start 1200 --count 1200
"""
import argparse
import json
import time

from finpii import Scanner

MAP = {"PS_NAME": "PERSON", "QT_RESIDENT_NUMBER": "RRN", "QT_MOBILE": "PHONE", "QT_PHONE": "PHONE", "TMI_EMAIL": "EMAIL",
       "QT_ACCOUNT_NUMBER": "ACCOUNT", "QT_CARD_NUMBER": "CARD", "QT_DRIVER_NUMBER": "DRIVER_LICENSE",
       "QT_PASSPORT_NUMBER": "PASSPORT", "LC_ADDRESS": "ADDRESS"}

ap = argparse.ArgumentParser()
ap.add_argument("data")
ap.add_argument("--llm")
ap.add_argument("--start", type=int, default=0)
ap.add_argument("--count", type=int, default=1200)
a = ap.parse_args()
with open(a.data, encoding="utf-8") as f:
    rows = json.load(f)[a.start:a.start + a.count]
docs = []
for i in range(0, len(rows), 20):
    text, gold = "", []
    for r in rows[i:i + 20]:
        gold += [(len(text) + p["begin"], len(text) + p["end"], MAP.get(p["label"])) for p in r["PII_set"]]
        text += r["sentence"] + "\n"
    docs.append((text, gold))

for thorough, mode in [(False, "rules"), (True, "rules")] + ([(True, "hybrid"), (False, "llm"), (True, "llm")] if a.llm else []):
    scanner = Scanner(mode=mode, llm=a.llm, thorough=thorough)
    began, counts = time.time(), {k: [0, 0, 0] for k in ("PERSON", "ADDRESS", "all")}
    for text, gold in docs:
        found = [(e.start, e.end, e.type) for e in scanner.scan(text).entities]
        for kind, n in counts.items():
            answers = [g for g in gold if g[2] and kind in (g[2], "all")]
            mine = [e for e in found if e[2] in MAP.values() and kind in (e[2], "all")]
            n[0] += sum(any(e[0] < g[1] and g[0] < e[1] and e[2] == g[2] for e in mine) for g in answers)
            n[1] += len(answers)
            n[2] += sum(not any(e[0] < g[1] and g[0] < e[1] for g in gold) for e in mine)
    print(f"{'thorough' if thorough else 'default'} {mode}  {(time.time() - began) / len(docs):.2f} s/document")
    for kind, (hit, total, wrong) in counts.items():
        print(f"  {kind:8} recall {hit / total:.2f} ({hit}/{total})  precision {hit / max(1, hit + wrong):.2f} ({wrong} false alarms)")
