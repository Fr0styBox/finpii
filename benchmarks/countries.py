"""미국, 영국, 싱가포르 문서로 finpii와 다른 도구를 비교한다. 데이터는 prepare_countries.py로 만든다.

  uv run --with presidio-analyzer --with presidio-sg-recognizers --with datafog --with scrubadub --with piigex --with redacta \\
    python benchmarks/countries.py uk uk_test.json            # Presidio와 DataFog는 spaCy의 en_core_web_lg가 필요하다
  uv run --with torch --with transformers python benchmarks/countries.py uk uk_test.json --tools privacy-filter --limit 1000

지표 (도구마다 유형 이름이 달라서 유형은 따지지 않는다)
  가려짐  정답 값의 글자가 하나도 빠짐없이 가려진 비율
  정밀도  찾은 구간 가운데 정답 표시와 겹치는 비율. 채점하지 않는 라벨(도시, 나이, 날짜 등)과 겹쳐도 맞은 것으로 본다.
          다른 도구의 날짜, 기관명, URL 등은 데이터에 정답이 없거나 다르게 표시되어 있어 오탐으로 세지 않는다. finpii는 찾은 것을 모두 센다.
다른 도구는 가능한 한 유리하게, 그 나라의 규칙을 모두 켜고 돌린다.
"""
import argparse
import json
import re
import time
from collections import Counter

SKIP = {"DATE_TIME", "DATE", "URL", "NRP", "ORGANIZATION", "ORG", "twitter", "url", "private_date", "private_url", "INTERNAL_CODE"}


def finpii_tools(country):
    import finpii
    base, more = finpii.Scanner(country), finpii.Scanner(country, thorough=True)
    return {"finpii 기본": lambda t: [(e.type, e.start, e.end) for e in base.scan(t).entities],
            "finpii 꼼꼼히": lambda t: [(e.type, e.start, e.end) for e in more.scan(t).entities]}


def presidio(country):
    import presidio_analyzer
    from pathlib import Path

    import yaml
    from presidio_analyzer import AnalyzerEngine, RecognizerRegistry, predefined_recognizers as known
    conf = yaml.safe_load((Path(presidio_analyzer.__file__).parent / "conf/default_recognizers.yaml").read_text())
    registry = RecognizerRegistry()
    registry.load_predefined_recognizers(languages=["en"], countries=[country])
    names = {type(r).__name__ for r in registry.recognizers}
    for r in conf["recognizers"]:   # 기본으로 꺼져 있는 그 나라의 규칙도 켠다
        if r.get("country_code") == country and r["name"] not in names and hasattr(known, r["name"]):
            registry.add_recognizer(getattr(known, r["name"])())
    if country == "sg":
        from presidio_sg_recognizers import all_recognizers
        for r in all_recognizers():
            if "INTERNAL_CODE" not in r.supported_entities:   # 사내 코드용 예시 규칙이라 뺀다
                registry.add_recognizer(r)
    engine = AnalyzerEngine(registry=registry)
    print("Presidio 규칙:", sorted(type(r).__name__ for r in engine.registry.recognizers))
    return {"Presidio" + (" + sg-recognizers" if country == "sg" else ""): lambda t: [(r.entity_type, r.start, r.end) for r in engine.analyze(t, language="en")]}


def datafog(country):
    from datafog import scan
    return {"DataFog (spaCy)": lambda t: [(e.type, e.start, e.end) for e in scan(t, engine="spacy").entities]}


def scrubadub(country):
    import scrubadub
    s = scrubadub.Scrubber(locale={"us": "en_US", "uk": "en_GB", "sg": "en_SG"}[country])
    return {"scrubadub": lambda t: [(f.type, f.beg, f.end) for f in s.iter_filth(t)]}


def piigex(country):
    from piigex import Scrubber
    s = Scrubber(regions=["intl"] + {"us": ["us"], "uk": ["gb"], "sg": []}[country])
    return {"piigex": lambda t: [(m.name, m.start, m.end) for m in s.scan(t)]}


def redacta(country):
    from redacta import redact

    def run(t):
        masked, _, values = redact(t)   # 위치를 주지 않아서 표시와 원래 값을 차례로 맞춰 되찾는다
        if not values:
            return []
        at, found = 0, []
        for part in re.split("(" + "|".join(map(re.escape, sorted(values, key=len, reverse=True))) + ")", masked):
            value = values.get(part, part)
            if not t.startswith(value, at):   # 줄바꿈 등이 바뀌어 맞지 않으면, 찾은 값이 나오는 모든 곳을 가린 것으로 본다
                return [(k.strip("[]").rsplit("_", 1)[0], m.start(), m.end()) for k, v in values.items() for m in re.finditer(re.escape(v), t)]
            if part in values:
                found.append((part.strip("[]").rsplit("_", 1)[0], at, at + len(value)))
            at += len(value)
        return found
    return {"redacta": run}


def privacy_filter(country):
    import torch
    from transformers import pipeline
    p = pipeline("token-classification", model="openai/privacy-filter", device="mps" if torch.backends.mps.is_available() else "cpu", aggregation_strategy="simple")

    done = {}

    def prepare(texts):   # 하나씩 돌리면 매우 느려서 비슷한 길이끼리 묶어 미리 돌린다
        texts = sorted(set(texts), key=len)
        done.update(zip(texts, p(texts, batch_size=16)))

    def run(t):
        found = []
        for e in done[t]:   # 한 값이 여러 조각으로 나오므로 붙어 있는 같은 유형은 합친다
            if found and found[-1][0] == e["entity_group"] and not t[found[-1][2]:e["start"]].strip():
                found[-1] = (found[-1][0], found[-1][1], e["end"])
            else:
                found.append((e["entity_group"], e["start"], e["end"]))
        return found
    run.prepare = prepare
    return {"OpenAI Privacy Filter": run}


TOOLS = {"finpii": finpii_tools, "presidio": presidio, "datafog": datafog, "scrubadub": scrubadub, "piigex": piigex, "redacta": redacta, "privacy-filter": privacy_filter}


def measure(tool, rows):
    seen, covered, right, wrong = Counter(), Counter(), Counter(), Counter()
    failed = took = 0
    if hasattr(tool, "prepare"):
        began = time.perf_counter()
        tool.prepare([r["text"] for r in rows])
        took = time.perf_counter() - began
    for r in rows:
        t, began = r["text"], time.perf_counter()
        try:
            pred = tool(t)
        except Exception:
            pred, failed = [], failed + 1
        took += time.perf_counter() - began
        mask = bytearray(len(t))
        for _, a, b in pred:
            mask[a:b] = b"\1" * (b - a)
        for s in r["spans"]:
            if s["kind"]:
                seen[s["kind"]] += 1
                covered[s["kind"]] += all(mask[i] or not t[i].isalnum() for i in range(s["start"], s["end"]))
        for k, a, b in pred:
            if k not in SKIP:
                (right if any(s["start"] < b and a < s["end"] for s in r["spans"]) else wrong)[k] += 1
    return seen, covered, right, wrong, failed, took / len(rows) * 1000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("country", choices=("us", "uk", "sg"))
    ap.add_argument("data")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--tools", nargs="*", default=["finpii", "presidio", "datafog", "scrubadub", "piigex", "redacta"])
    a = ap.parse_args()
    with open(a.data, encoding="utf-8") as f:
        rows = json.load(f)[:a.limit]
    print(f"{a.country} 문서 {len(rows):,}건")
    for key in a.tools:
        for name, tool in TOOLS[key](a.country).items():
            seen, covered, right, wrong, failed, ms = measure(tool, rows)
            print(f"\n{name}: 가려짐 {covered.total() / seen.total():.3f}  정밀도 {right.total() / ((right + wrong).total() or 1):.3f}  정답 {seen.total():,}개  {ms:.2f} ms/문서"
                  + (f"  실패 {failed}건" if failed else ""))
            print("  " + "  ".join(f"{k} {covered[k] / n:.3f}" for k, n in seen.most_common()), flush=True)
            print("  많은 오탐:", wrong.most_common(6), flush=True)


if __name__ == "__main__":
    main()
