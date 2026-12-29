// Runs the released finpii package in the browser with Pyodide. The text typed here is never sent anywhere.
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/";
const T = JSON.parse(document.getElementById("strings").textContent);
const $ = (id) => document.getElementById(id);
const input = $("input"), output = $("output"), status = $("status"), rows = $("rows"), thorough = $("thorough");
let scan = null, last = null, timer = 0;

// Python counts characters differently from JavaScript, so the text is cut into parts on the Python side.
const BRIDGE = `
import json
import finpii

_scanners = {}

def _scan(text, country, thorough):
    key = (country, thorough)
    if key not in _scanners:
        _scanners[key] = finpii.Scanner(country=country, thorough=thorough)
    r = _scanners[key].scan(text)
    parts, pos = [], 0
    for e in r.entities:
        parts.append({"text": text[pos:e.start]})
        parts.append({"text": text[e.start:e.end], "label": e.label, "level": e.level, "status": e.status.value, "reason": e.reason, "basis": list(e.basis)})
        pos = e.end
    parts.append({"text": text[pos:]})
    return json.dumps({"level": r.level, "parts": parts})
_scan
`;

const picked = (name) => document.querySelector(`input[name=${name}]:checked`).value;

function cell(text) {
  const td = document.createElement("td");
  td.textContent = text;
  return td;
}

function draw() {
  if (!last) return;
  const masked = picked("view") === "masked";
  const found = last.parts.filter((p) => p.label);
  output.replaceChildren(...last.parts.map((p) => {
    if (!p.label) return document.createTextNode(p.text);
    const mark = document.createElement("mark");
    mark.className = `l${p.level}${p.status === "suspected" ? " suspected" : ""}`;
    mark.textContent = masked ? `[${p.label}]` : p.text;
    if (!masked) {
      const level = document.createElement("small");
      level.textContent = p.level;
      mark.append(level);
    }
    return mark;
  }));
  rows.replaceChildren(...found.map((p) => {
    const tr = document.createElement("tr");
    tr.append(cell(p.level), cell(p.label), cell(T[p.status]), cell(p.reason), cell(p.basis.join("; ")));
    return tr;
  }));
  $("details").hidden = found.length === 0;
  status.textContent = found.length === 0 ? T.none
    : T.found.replace("{n}", found.length).replace("{level}", last.level ?? T.unclear);
}

function run() {
  if (!scan) return;
  last = JSON.parse(scan(input.value, picked("country"), thorough.checked));
  draw();
}

async function load() {
  status.textContent = T.loading;
  const pyodide = await loadPyodide({ indexURL: PYODIDE });
  const release = await (await fetch("https://pypi.org/pypi/finpii/json")).json();
  const wheel = release.urls.find((u) => u.packagetype === "bdist_wheel");
  const file = await fetch(wheel.url);
  if (!file.ok) throw new Error(`package download failed: ${file.status}`);
  pyodide.unpackArchive(await file.arrayBuffer(), "wheel");
  scan = pyodide.runPython(BRIDGE);
  $("version").textContent = `finpii ${release.info.version}`;
  run();
}

input.value = SAMPLES[picked("country")];
input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 200); });
thorough.addEventListener("change", run);
for (const r of document.querySelectorAll("input[name=view]")) r.addEventListener("change", draw);
for (const r of document.querySelectorAll("input[name=country]")) {
  r.addEventListener("change", () => {
    // Replace the text only if it is still one of our samples or empty.
    if (!input.value.trim() || Object.values(SAMPLES).includes(input.value)) input.value = SAMPLES[r.value];
    run();
  });
}
load().catch((e) => { console.error(e); status.textContent = T.failed; });
