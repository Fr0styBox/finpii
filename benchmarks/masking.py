"""개인정보가 얼마나 가려지는지 잰다. README의 성능 표는 이 파일로 만든다.

  uv run --with ko-pii --with maskingtape python benchmarks/masking.py ko test_track_a.jsonl
  uv run python benchmarks/masking.py en en_test.json          # prepare_gretel.py로 만든 파일

지표
  가려짐   정답 값의 글자가 하나도 빠짐없이 가려진 비율. 유형은 달라도 된다 (문서를 가리는 것이 목적이므로).
  찾음     유형까지 맞게 찾은 비율(재현율). 구간이 겹치면 맞힌 것으로 본다.
  정밀도   찾은 것 중 정답과 유형이 맞는 비율. 정답에 라벨이 빠진 값도 오탐으로 센다.
  과잉     개인정보가 아닌데 가려진 글자가 문서 전체에서 차지하는 비율
한국어는 K-PII-Bench 평가용 전체를 쓰고, 문장 틀이 49개뿐이라 틀마다 평균을 낸 값도 함께 적는다.
영어 정답 가운데 '[Phone Number]' 같은 빈칸 표시와 숫자가 없는 번호는 실제 값이 아니라서 뺀다.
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
    tools = {"finpii (확정)": lambda t: spans(base.scan(t).confirmed), "finpii (확정+의심)": lambda t: spans(base.scan(t).entities),
             "finpii (꼼꼼히)": lambda t: spans(more.scan(t).entities)}
print(f"문서 {len(data):,}건" + (f", 문장 틀 {len({r['template_text'] for r in data})}개" if ko else ""))
for name, tool in tools.items():
    m = measure(tool, data, ko)
    n, tp, fp = m["seen"].total(), m["hit"].total(), m["wrong"].total()
    p, r = tp / (tp + fp), tp / n
    print(f"\n{name}: 가려짐 {m['covered'].total() / n:.3f}" + (f" (틀 평균 {m['macro']:.3f})" if ko else "")
          + f"  찾음 {r:.3f}  정밀도 {p:.3f}  F1 {2 * p * r / (p + r):.3f}  과잉 {m['over']:.3f}  정답 {n:,}개  {m['ms']:.2f} ms/문서")
    for k, total in m["seen"].most_common():
        print(f"  {k:15} 가려짐 {m['covered'][k] / total:.3f}  찾음 {m['hit'][k] / total:.3f}  정밀도 {m['hit'][k] / ((m['hit'][k] + m['wrong'][k]) or 1):.3f}  (정답 {total:,})")
