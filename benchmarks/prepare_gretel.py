"""Gretel 금융 문서에서 개발용과 평가용을 나눈다.

데이터: https://huggingface.co/datasets/gretelai/synthetic_pii_finance_multilingual (Apache-2.0)
이 데이터는 파일마다 나눈 기준이 달라 같은 문서가 여러 파일에 들어 있다. 규칙을 고치며 본 적이 있는 문서는 모두 개발용으로 두고,
한 번도 보지 않은 영어 문서에서 12,000건을 평가용으로 뽑는다.

  uv run --with pyarrow python benchmarks/prepare_gretel.py default_train.parquet default_test.parquet English_train.parquet 출력폴더
"""
import json
import random
import sys
from pathlib import Path

import pyarrow.parquet as pq


def english(path):
    return [{"text": r["generated_text"], "spans": json.loads(r["pii_spans"])} for r in pq.read_table(path).to_pylist() if r["language"] == "English"]


def sample(rows, seed):
    rows = list(rows)
    random.Random(seed).shuffle(rows)
    return {r["text"] for r in rows[:3000]}


train, test, extra = map(english, sys.argv[1:4])
seen = sample(train, 0) | sample(extra, 0) | sample(train, 7)  # 이전 버전까지 규칙을 고칠 때 본 문서
old_test = {r["text"] for r in test}                            # 이전 버전의 점수를 잰 문서
every = list({r["text"]: r for r in train + test + extra}.values())
fresh = [r for r in every if r["text"] not in seen and r["text"] not in old_test]
random.Random(20261228).shuffle(fresh)
out = Path(sys.argv[4])
for name, rows in (("en_test.json", fresh[:12000]), ("en_dev.json", [r for r in every if r["text"] in seen and r["text"] not in old_test] + fresh[12000:])):
    (out / name).write_text(json.dumps(rows), encoding="utf-8")
    print(name, len(rows))
