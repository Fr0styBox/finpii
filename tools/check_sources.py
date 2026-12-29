"""Check whether the laws and guidelines cited in the policy files have changed since.

Each source in policies/*.json has a phrase (check) that should be on its official site. If the phrase is gone, the text was probably
amended: read the new text, then update the level, grounds, version and check. This tool does not judge whether a level is right.

  python tools/check_sources.py
"""
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

POLICIES = Path(__file__).parent.parent / "src/finpii/policies"


_DOWN: dict[str, Exception] = {}  # Sites that did not respond. Other sources on the same site are not waited for again.


def fetch(url: str) -> str:
    host = urllib.parse.urlsplit(url).netloc
    if host in _DOWN:
        raise _DOWN[host]
    request = urllib.request.Request(urllib.parse.quote(url, safe=":/?&=%"), headers={"User-Agent": "Mozilla/5.0 (compatible; source-check)"})
    for wait in (5, 20, 0):
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError:
            if not wait:
                raise
            time.sleep(wait)
        except (urllib.error.URLError, OSError) as e:
            if not wait:
                _DOWN[host] = e
                raise
            time.sleep(wait)


def squeeze(s: str) -> str:
    return re.sub(r"\s", "", html.unescape(s))


changed, failed = [], []
for path in sorted(POLICIES.glob("*.json")):
    for s in json.loads(path.read_text(encoding="utf-8"))["sources"]:
        name = f"{path.stem}: {s['title']} ({s.get('version', 'no version')})"
        if "check" not in s:
            print(f"by hand    {name}\n           {s['url']}")
            continue
        try:
            ok = squeeze(s["check"]) in squeeze(fetch(s.get("check_url", s["url"])))
        except (urllib.error.URLError, OSError) as e:
            failed.append(name)
            print(f"no access  {name}: {e}")
            continue
        print(f"{'unchanged ' if ok else 'CHANGED?  '} {name}")
        if not ok:
            changed.append(f"{name}\n  {s['url']}")
if changed:
    print("\nSources to read again:\n" + "\n".join(changed))
if failed:
    print(f"\nSources that could not be checked: {len(failed)}. This does not mean the law changed. Try again later.")
sys.exit(1 if changed or failed else 0)
