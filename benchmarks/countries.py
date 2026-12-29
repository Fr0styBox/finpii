"""Compare finpii with other tools on US, UK and Singapore documents. Build the data with prepare_countries.py.

  uv run --with presidio-analyzer --with presidio-sg-recognizers --with datafog --with scrubadub --with piigex --with redacta \\
    python benchmarks/countries.py uk uk_test.json            # Presidio and DataFog need spaCy's en_core_web_lg
  uv run --with torch --with transformers python benchmarks/countries.py uk uk_test.json --tools privacy-filter --limit 1000

Measures (types are ignored, because each tool names them differently)
  masked     share of answers with every character masked
  precision  share of finds that overlap an answer. Finds that overlap each other count once. Overlapping a label that is not scored (city, age, date and so on) also counts as right.
          Dates, organisations, URLs and so on from other tools are not counted as false alarms, because the data has no answers for them or marks them differently. For finpii everything counts.
Other tools run in the setup that favours them most, with every rule for the country turned on.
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
    return {"finpii default": lambda t: [(e.type, e.start, e.end) for e in base.scan(t).entities],
            "finpii thorough": lambda t: [(e.type, e.start, e.end) for e in more.scan(t).entities]}


def presidio(country):
    import presidio_analyzer
    from pathlib import Path

    import yaml
    from presidio_analyzer import AnalyzerEngine, RecognizerRegistry, predefined_recognizers as known
    conf = yaml.safe_load((Path(presidio_analyzer.__file__).parent / "conf/default_recognizers.yaml").read_text())
    registry = RecognizerRegistry()
    registry.load_predefined_recognizers(languages=["en"], countries=[country])
    names = {type(r).__name__ for r in registry.recognizers}
    for r in conf["recognizers"]:   # also turn on this country's rules that are off by default
        if r.get("country_code") == country and r["name"] not in names and hasattr(known, r["name"]):
            registry.add_recognizer(getattr(known, r["name"])())
    if country == "sg":
        from presidio_sg_recognizers import all_recognizers
        for r in all_recognizers():
            if "INTERNAL_CODE" not in r.supported_entities:   # an example rule for in-house codes, so leave it out
                registry.add_recognizer(r)
    engine = AnalyzerEngine(registry=registry)
    print("Presidio rules:", sorted(type(r).__name__ for r in engine.registry.recognizers))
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
        masked, _, values = redact(t)   # It gives no offsets, so match the placeholders with the original values in order
        if not values:
            return []
        at, found = 0, []
        for part in re.split("(" + "|".join(map(re.escape, sorted(values, key=len, reverse=True))) + ")", masked):
            value = values.get(part, part)
            if not t.startswith(value, at):   # If line breaks and the like changed and they do not match, treat every place the found value appears as masked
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

    def prepare(texts):   # One at a time is very slow, so group texts of similar length and run them first
        texts = sorted(set(texts), key=len)
        done.update(zip(texts, p(texts, batch_size=16)))

    def run(t):
        found = []
        for e in done[t]:   # One value comes out in several pieces, so join adjacent ones of the same type
            if found and found[-1][0] == e["entity_group"] and not t[found[-1][2]:e["start"]].strip():
                found[-1] = (found[-1][0], found[-1][1], e["end"])
            else:
                found.append((e["entity_group"], e["start"], e["end"]))
        return found
    run.prepare = prepare
    return {"OpenAI Privacy Filter": run}


TOOLS = {"finpii": finpii_tools, "presidio": presidio, "datafog": datafog, "scrubadub": scrubadub, "piigex": piigex, "redacta": redacta, "privacy-filter": privacy_filter}


def merge(pred):
    """Join overlapping finds. Presidio, for example, reports one number as a phone, a bank account and a licence, and that must not count as three errors."""
    out = []
    for k, a, b in sorted(pred, key=lambda p: (p[1], -p[2])):
        if out and a < out[-1][2]:
            out[-1][2] = max(b, out[-1][2])
        else:
            out.append([k, a, b])
    return out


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
        for k, a, b in merge(p for p in pred if p[0] not in SKIP):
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
    print(f"{a.country}: {len(rows):,} documents")
    for key in a.tools:
        for name, tool in TOOLS[key](a.country).items():
            seen, covered, right, wrong, failed, ms = measure(tool, rows)
            print(f"\n{name}: masked {covered.total() / seen.total():.3f}  precision {right.total() / ((right + wrong).total() or 1):.3f}  {seen.total():,} answers  {ms:.2f} ms/document"
                  + (f"  {failed} failed" if failed else ""))
            print("  " + "  ".join(f"{k} {covered[k] / n:.3f}" for k, n in seen.most_common()), flush=True)
            print("  most common false alarms:", wrong.most_common(6), flush=True)


if __name__ == "__main__":
    main()
