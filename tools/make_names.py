"""영어 이름 목록(src/finpii/names_en.txt)을 만든다.

자료: 미국 인구조사국의 1990년 이름 빈도표 (미국 정부 저작물이라 저작권이 없다)
  https://www2.census.gov/topics/genealogy/1990surnames/  dist.male.first, dist.female.first, dist.all.last
이름은 전부, 성은 흔한 순서로 12,000개를 쓴다.  python tools/make_names.py 자료폴더
"""
import sys
from pathlib import Path


def load(name, limit=None):
    with open(Path(sys.argv[1]) / name) as f:
        return [line.split()[0].capitalize() for line in f][:limit]


out = Path(__file__).parent.parent / "src/finpii/names_en.txt"
first = sorted(set(load("dist.male.first")) | set(load("dist.female.first")))
out.write_text(" ".join(first) + "\n" + " ".join(sorted(load("dist.all.last", 12000))) + "\n")
print(len(first), out.stat().st_size)
