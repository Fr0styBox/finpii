"""영어 금융 문서(gretelai/synthetic_pii_finance_multilingual, Apache-2.0)로 uk·sg 규칙을 확인한다.

데이터: https://huggingface.co/datasets/gretelai/synthetic_pii_finance_multilingual (English)
입력은 [{"text": ..., "spans": [{"start", "end", "label"}]}] 형태의 JSON이다.
전화번호와 주소는 여러 나라 형식이 섞여 있어 채점하지 않는다.
"""
import argparse
import json
import random
from collections import Counter

import finpii

GOLD = {"name": "PERSON", "first_name": "PERSON", "last_name": "PERSON", "email": "EMAIL", "credit_card_number": "CARD", "iban": "IBAN", "ipv4": "IP",
        "date_of_birth": "BIRTH_DATE", "customer_id": "CUSTOMER_ID", "employee_id": "EMPLOYEE_ID", "password": "SECRET", "account_pin": "SECRET",
        "api_key": "SECRET", "passport_number": "PASSPORT", "credit_card_security_code": "CARD_SECRET"}

ap = argparse.ArgumentParser()
ap.add_argument("data")
ap.add_argument("--country", default="uk")
ap.add_argument("--limit", type=int, default=3000)
ap.add_argument("--errors", type=int, default=0)
a = ap.parse_args()
rows = json.load(open(a.data, encoding="utf-8"))
random.Random(0).shuffle(rows)
rows = rows[:a.limit]
s = finpii.Scanner(a.country)
kinds = list(dict.fromkeys(GOLD.values()))
print(f"문서 {len(rows)}건, country={a.country}")
for title, attr in (("확정", "confirmed"), ("확정+의심", "entities")):
    tp, fp, fn, shown = Counter(), Counter(), Counter(), Counter()
    for r in rows:
        gold = [(GOLD[p["label"]], p["start"], p["end"]) for p in r["spans"] if p["label"] in GOLD]
        pred = [(e.type, e.start, e.end) for e in getattr(s.scan(r["text"]), attr) if e.type in kinds]
        overlap = lambda x, y: x[0] == y[0] and x[1] < y[2] and y[1] < x[2]
        misses = [("FN", g) for g in gold if not any(overlap(g, p) for p in pred)]
        wrong = [("FP", p) for p in pred if not any(overlap(g, p) for g in gold)]
        tp.update(g[0] for g in gold if any(overlap(g, p) for p in pred))
        fn.update(g[0] for _, g in misses)
        fp.update(p[0] for _, p in wrong)
        for k, (t, b, e) in misses + wrong:
            shown[k, t] += 1
            if attr == "confirmed" and shown[k, t] <= a.errors:
                print(f"  {k} {t}: {r['text'][max(0, b - 30):b]!r} >>{r['text'][b:e]}<< {r['text'][e:e + 15]!r}")
    print(f"\n[{title}]")
    for k in kinds:
        p, r = tp[k] / ((tp[k] + fp[k]) or 1), tp[k] / ((tp[k] + fn[k]) or 1)
        print(f"  {k:12} P {p:.3f}  R {r:.3f}  (정답 {tp[k] + fn[k]}, 오탐 {fp[k]})")
