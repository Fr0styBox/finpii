"""Build the list of English names (src/finpii/names_en.txt).

Source: 1990 name frequency tables of the US Census Bureau (a US government work, so not under copyright)
  https://www2.census.gov/topics/genealogy/1990surnames/  dist.male.first, dist.female.first, dist.all.last
All first names, and the 12,000 most common surnames.  python tools/make_names.py DATA_FOLDER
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
