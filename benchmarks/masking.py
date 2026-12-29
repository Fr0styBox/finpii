"""Measure how much personal data gets masked. The Korean and finance results in the README come from this file.

  uv run --with ko-pii --with maskingtape python benchmarks/masking.py ko test_track_a.jsonl
  uv run python benchmarks/masking.py en en_test.json          # file made by prepare_gretel.py

Measures
  masked     share of answers with every character masked. The type may differ, since the aim is to mask the document.
  found      share found with the right type (recall). Overlapping spans count.
  precision  share of finds that match an answer and its type. Values missing from the answers also count as false alarms.
  excess     share of the whole text that was masked without being personal data
For Korean this uses the whole K-PII-Bench test set. It has only 49 sentence templates, so the average per template is shown too.
Placeholders such as '[Phone Number]' and numbers without digits are left out of the English answers, because they are not real values.
"""
import argparse
import json
import time
from collections import Counter, defaultdict

from k_pii_bench import GOLD as KO, load_tools

EN = {"name": "PERSON", "first_name": "PERSON", "last_name": "PERSON", "email": "EMAIL", "credit_card_number": "CARD", "iban": "IBAN", "ipv4": "IP", "ipv6": "IP",
      "date_of_birth": "BIRTH_DATE", "customer_id": "CUSTOMER_ID", "employee_id": "EMPLOYEE_ID", "password": "SECRET", "account_pin": "SECRET", "api_key": "SECRET",
      "passport_number": "PASSPORT", "credit_card_security_code": "CARD_SECRET", "ssn": "SSN", "driver_license_number": "DRIVER_LICENSE",
      "bank_routing_number": "ROUTING_NO", "phone_number": "PHONE", "street_address": "ADDRESS", "bban": "ACCOUNT"}


def golds(row, ko):
    t = row["text"]
    for g in row["entities"] if ko else row["spans"]:
        kind, a, b = (KO if ko else EN).get(g["type" if ko else "label"]), g["start"], g["end"]
        if kind is None or not ko and (b <= a or b > len(t) or "[" in t[a:b] or kind not in ("PERSON", "ADDRESS", "EMAIL", "SECRET") and not any(c.isdigit() for c in t[a:b])):
            continue
        yield kind, a, b


def measure(tool, rows, ko):
    hit, seen, covered, wrong = Counter(), Counter(), Counter(), Counter()
    groups = defaultdict(lambda: [0, 0])
    over = chars = 0
    began = time.perf_counter()
    predictions = [tool(r["text"]) for r in rows]
    took = time.perf_counter() - began
    for r, pred in zip(rows, predictions):
        t = r["text"]
        mask, truth = bytearray(len(t)), bytearray(len(t))
        for _, a, b in pred:
            mask[a:b] = b"\1" * (b - a)
        for g in r["entities"] if ko else r["spans"]:
            truth[g["start"]:min(g["end"], len(t))] = b"\1" * max(0, min(g["end"], len(t)) - g["start"])
        gold = list(golds(r, ko))
        for k, a, b in gold:
            ok = all(mask[i] or not t[i].isalnum() for i in range(a, b))
            seen[k] += 1
            covered[k] += ok
            hit[k] += any(p[0] == k and p[1] < b and a < p[2] for p in pred)
            group = groups[r.get("template_text", "")]
            group[0] += ok
            group[1] += 1
        kinds = set((KO if ko else EN).values())
        wrong.update(p[0] for p in pred if p[0] in kinds and not any(p[0] == k and p[1] < b and a < p[2] for k, a, b in gold))
        over += sum(1 for x, y in zip(mask, truth) if x and not y)
        chars += len(t)
    return {"hit": hit, "seen": seen, "covered": covered, "wrong": wrong, "over": over / chars, "ms": took / len(rows) * 1000,
            "macro": sum(a / b for a, b in groups.values()) / len(groups)}


ap = argparse.ArgumentParser()
ap.add_argument("language", choices=("ko", "en"))
ap.add_argument("data")
ap.add_argument("--limit", type=int)
ap.add_argument("--tools", nargs="*", default=["finpii", "ko-pii", "maskingtape"])
a = ap.parse_args()
ko = a.language == "ko"
with open(a.data, encoding="utf-8") as f:
    data = ([json.loads(line) for line in f] if ko else json.load(f))[:a.limit]
if ko:
    tools = load_tools(a.tools)
else:
    import finpii
    base, more = finpii.Scanner("us"), finpii.Scanner("us", thorough=True)
    spans = lambda es: [(e.type, e.start, e.end) for e in es]
    tools = {"finpii (confirmed)": lambda t: spans(base.scan(t).confirmed), "finpii (confirmed+suspected)": lambda t: spans(base.scan(t).entities),
             "finpii (thorough)": lambda t: spans(more.scan(t).entities)}
print(f"{len(data):,} documents" + (f", {len({r['template_text'] for r in data})} sentence templates" if ko else ""))
for name, tool in tools.items():
    m = measure(tool, data, ko)
    n, tp, fp = m["seen"].total(), m["hit"].total(), m["wrong"].total()
    p, r = tp / (tp + fp), tp / n
    print(f"\n{name}: masked {m['covered'].total() / n:.3f}" + (f" (average per template {m['macro']:.3f})" if ko else "")
          + f"  found {r:.3f}  precision {p:.3f}  F1 {2 * p * r / (p + r):.3f}  excess {m['over']:.3f}  {n:,} answers  {m['ms']:.2f} ms/document")
    for k, total in m["seen"].most_common():
        print(f"  {k:15} masked {m['covered'][k] / total:.3f}  found {m['hit'][k] / total:.3f}  precision {m['hit'][k] / ((m['hit'][k] + m['wrong'][k]) or 1):.3f}  ({total:,} answers)")
