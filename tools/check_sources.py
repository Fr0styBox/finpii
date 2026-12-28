"""정책 파일이 인용한 법령과 지침이 그 뒤로 바뀌었는지 확인한다.

policies/*.json의 출처마다 공식 사이트에 있어야 할 글귀(check)를 적어 두었다. 글귀가 없으면 개정됐다는 뜻이니
새 조문을 읽고 정책의 등급·근거·version·check를 고친다. 이 도구는 등급이 맞는지는 판단하지 않는다.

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


_DOWN: dict[str, Exception] = {}  # 접속되지 않은 사이트. 같은 사이트의 다른 출처에서 또 기다리지 않는다.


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
        name = f"{path.stem}: {s['title']} ({s.get('version', '판본 없음')})"
        if "check" not in s:
            print(f"직접 확인  {name}\n           {s['url']}")
            continue
        try:
            ok = squeeze(s["check"]) in squeeze(fetch(s.get("check_url", s["url"])))
        except (urllib.error.URLError, OSError) as e:
            failed.append(name)
            print(f"접속 실패  {name}: {e}")
            continue
        print(f"{'그대로    ' if ok else '바뀐 듯함'} {name}")
        if not ok:
            changed.append(f"{name}\n  {s['url']}")
if changed:
    print("\n다시 읽어야 할 출처:\n" + "\n".join(changed))
if failed:
    print(f"\n확인하지 못한 출처 {len(failed)}건. 법이 바뀌었다는 뜻은 아닙니다. 나중에 다시 돌려 보세요.")
sys.exit(1 if changed or failed else 0)
