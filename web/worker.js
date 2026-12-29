// Runs the same Python package as the command line, inside the browser. No request carries a drawing.
import { loadPyodide } from "./vendor/pyodide/pyodide.mjs";

let ready;
async function boot() {
  const py = await loadPyodide({ indexURL: new URL("./vendor/pyodide/", import.meta.url).href });
  await py.loadPackage(["numpy", "cryptography", "charset-normalizer"], { messageCallback: () => {} });
  const base = new URL("./vendor/", import.meta.url).href;
  for (const file of ["pdfminer.zip", "remeasure.zip"]) {
    const res = await fetch(base + file);
    if (!res.ok) throw new Error(file + " " + res.status);
    py.unpackArchive(await res.arrayBuffer(), "zip", { extractDir: "/lib/app" });
  }
  py.runPython(`
import sys, json
sys.path.insert(0, "/lib/app")
import numpy as np
from remeasure.compare import compare_pdfs, to_dict

def run(old, new, pages_old, pages_new, scale, results):
    def grey(pages):
        return [np.frombuffer(p.data.to_bytes(), dtype=np.uint8).reshape(p.height, p.width) for p in pages]
    report = compare_pdfs(old.to_bytes(), new.to_bytes(), grey(pages_old), grey(pages_new), scale, results)
    return json.dumps(to_dict(report))
`);
  return py;
}

self.onmessage = async ({ data }) => {
  try {
    if (data.type === "boot") { ready ??= boot(); await ready; self.postMessage({ type: "ready" }); return; }
    ready ??= boot();
    const py = await ready;
    const run = py.globals.get("run");
    const json = run(data.old, data.new, data.pagesOld, data.pagesNew, data.scale, data.results);
    self.postMessage({ type: "report", report: JSON.parse(json) });
  } catch (err) {
    self.postMessage({ type: "error", message: String(err.message || err) });
  }
};
