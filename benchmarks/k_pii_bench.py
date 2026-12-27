"""K-PII-Bench로 finpii와 다른 라이브러리를 같은 조건에서 비교한다.

데이터: https://huggingface.co/datasets/woohyun212/k-pii-bench (CC BY 4.0)
사용법:
  uv run --with ko-pii --with maskingtape python benchmarks/k_pii_bench.py test_track_a.jsonl --domains financial insurance

채점: 유형이 같고 구간이 겹치면 맞힌 것으로 본다. 공백·조사 경계 차이는 감점하지 않는다.
모든 도구가 지원하는 유형만 비교한다. 정답이 없는 유형의 탐지는 세지 않는다.
"""
import argparse
import json
import random
import time
from collections import Counter

GOLD = {"PERSON": "PERSON", "KR_RRN": "RRN", "KR_PHONE_NUMBER": "PHONE", "EMAIL_ADDRESS": "EMAIL",
        "KR_BANK_ACCOUNT": "ACCOUNT", "CREDIT_CARD": "CARD", "KR_DRIVER_LICENSE": "DRIVER_LICENSE",
        "KR_PASSPORT": "PASSPORT", "KR_LOCATION": "ADDRESS", "DATE_OF_BIRTH": "BIRTH_DATE"}
TYPES = list(dict.fromkeys(GOLD.values()))


def load_tools(names):
    tools = {}
    if "finpii" in names:
        import finpii
        s = finpii.Scanner()
        tools["finpii (확정)"] = lambda t: [(e.type, e.start, e.end) for e in s.scan(t).confirmed]
        tools["finpii (확정+의심)"] = lambda t: [(e.type, e.start, e.end) for e in s.scan(t).entities]
        more = finpii.Scanner(thorough=True)
        tools["finpii (꼼꼼히)"] = lambda t: [(e.type, e.start, e.end) for e in more.scan(t).entities]
    if "ko-pii" in names:
        from ko_pii.detect import detect_all
        ko = {"DT_BIRTH": "BIRTH_DATE"}
        tools["ko-pii"] = lambda t: [(ko.get(d.label, d.label), d.start, d.end) for d in detect_all(t)]
    if "maskingtape" in names:
        from maskingtape import Pipeline
        p = Pipeline()
        mt = {"name": "PERSON", "rrn": "RRN", "account": "ACCOUNT", "card": "CARD", "phone": "PHONE", "email": "EMAIL",
             "address": "ADDRESS", "passport": "PASSPORT", "birth": "BIRTH_DATE", "birthdate": "BIRTH_DATE",
             "birth_date": "BIRTH_DATE", "driver_license": "DRIVER_LICENSE", "license": "DRIVER_LICENSE"}
        tools["maskingtape"] = lambda t: [(mt.get(d.kind, d.kind), d.start, d.end) for d in p.anonymize(t).detections]
    return tools


def score(tool, rows, on_error=None):
    tp, fp, fn = Counter(), Counter(), Counter()
    kinds = Counter()
    began = time.perf_counter()
    predictions = [tool(r["text"]) for r in rows]
    took = time.perf_counter() - began
    for r, pred in zip(rows, predictions):
        kinds.update(p[0] for p in pred)
        gold = [(GOLD[e["type"]], e["start"], e["end"]) for e in r["entities"] if e["type"] in GOLD]
        pred = [p for p in pred if p[0] in TYPES]
        hit = set()
        for g in gold:
            i = next((i for i, p in enumerate(pred) if i not in hit and p[0] == g[0] and p[1] < g[2] and g[1] < p[2]), None)
            if i is None:
                fn[g[0]] += 1
                if on_error:
                    on_error("FN", g, r["text"])
            else:
                hit.add(i)
                tp[g[0]] += 1
        for i, p in enumerate(pred):
            if i not in hit:
                fp[p[0]] += 1
                if on_error:
                    on_error("FP", p, r["text"])
    return tp, fp, fn, took, kinds


def prf(tp, fp, fn):
    p, r = tp / ((tp + fp) or 1), tp / ((tp + fn) or 1)
    return p, r, 2 * p * r / ((p + r) or 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("--domains", nargs="*")
    ap.add_argument("--per-template", action="store_true", help="같은 틀에서 만든 문서는 한 건만 사용")
    ap.add_argument("--limit", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tools", nargs="*", default=["finpii", "ko-pii", "maskingtape"])
    ap.add_argument("--errors", type=int, default=0, help="finpii 확정 결과의 유형별 오류 예시 수")
    a = ap.parse_args()
    with open(a.data, encoding="utf-8") as f:
        rows = [r for r in map(json.loads, f) if not a.domains or r["domain"] in a.domains]
    random.Random(a.seed).shuffle(rows)
    if a.per_template:
        rows = list({r["template_id"]: r for r in rows}.values())
    rows = rows[:a.limit]
    print(f"문서 {len(rows)}건")
    for name, tool in load_tools(a.tools).items():
        seen = Counter()

        def show(kind, span, text):
            seen[kind, span[0]] += 1
            if seen[kind, span[0]] <= a.errors:
                s, e = span[1:]
                print(f"  {kind} {span[0]}: {text[max(0, s-25):s]!r} >>{text[s:e]}<< {text[e:e+20]!r}")

        tp, fp, fn, took, kinds = score(tool, rows, show if a.errors and "의심" not in name else None)
        total = prf(tp.total(), fp.total(), fn.total())
        print(f"\n{name}: P {total[0]:.3f}  R {total[1]:.3f}  F1 {total[2]:.3f}  ({took / len(rows) * 1000:.2f} ms/문서)")
        for t in TYPES:
            p, r, f1 = prf(tp[t], fp[t], fn[t])
            print(f"  {t:15} P {p:.3f}  R {r:.3f}  F1 {f1:.3f}  (정답 {tp[t] + fn[t]})")
        other = {k: v for k, v in kinds.items() if k not in TYPES}
        print("  채점 제외 유형:", other)


if __name__ == "__main__":
    main()
