"""Assemble the static site: page, demo, numbers, and the runtime for the browser.

    python scripts/build_site.py [--out site]

Third-party files are pinned and checked against their SHA-256 (or npm integrity) and served from
the site itself, so visitors contact no other server.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
PYODIDE = "314.0.8"
PDFJS = "6.5.438"
PDFMINER = "20260107"
PACKAGES = ["numpy", "cryptography", "charset-normalizer"]


def get(url: str) -> bytes:
    CACHE.mkdir(exist_ok=True)
    path = CACHE / hashlib.sha1(url.encode()).hexdigest()
    if not path.exists():
        request = urllib.request.Request(url, headers={"User-Agent": "remeasure-build"})
        with urllib.request.urlopen(request, timeout=120) as r:
            path.write_bytes(r.read())
    return path.read_bytes()


def checked(data: bytes, sha256: str, name: str) -> bytes:
    if hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"checksum mismatch: {name}")
    return data


def pyodide(out: Path) -> None:
    out.mkdir(parents=True)
    npm = json.loads(get(f"https://registry.npmjs.org/pyodide/{PYODIDE}"))
    core = npm_files(npm)
    for name in ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"):
        (out / name).write_bytes(core[f"package/{name}"])
    lock = json.loads((out / "pyodide-lock.json").read_text(encoding="utf8"))
    wanted, todo = set(), list(PACKAGES)
    while todo:
        name = todo.pop()
        if name not in wanted:
            wanted.add(name)
            todo += lock["packages"][name]["depends"]
    for name in sorted(wanted):
        p = lock["packages"][name]
        data = get(f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full/{p['file_name']}")
        (out / p["file_name"]).write_bytes(checked(data, p["sha256"], name))


def npm_files(meta: dict) -> dict[str, bytes]:
    data = get(meta["dist"]["tarball"])
    algorithm, digest = meta["dist"]["integrity"].split("-", 1)
    if base64.b64encode(hashlib.new(algorithm, data).digest()).decode() != digest:
        raise SystemExit(f"integrity mismatch: {meta['name']}")
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def pdfjs(out: Path) -> None:
    files = npm_files(json.loads(get(f"https://registry.npmjs.org/pdfjs-dist/{PDFJS}")))
    for name, data in files.items():
        rel = name.removeprefix("package/")
        keep = rel in ("build/pdf.min.mjs", "build/pdf.worker.min.mjs", "LICENSE")
        if keep or rel.split("/")[0] in ("cmaps", "standard_fonts", "wasm"):
            target = out / rel.removeprefix("build/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def python_code(out: Path) -> None:
    meta = json.loads(get(f"https://pypi.org/pypi/pdfminer.six/{PDFMINER}/json"))
    wheel = next(u for u in meta["urls"] if u["filename"].endswith("py3-none-any.whl"))
    source = zipfile.ZipFile(io.BytesIO(checked(get(wheel["url"]), wheel["digests"]["sha256"], "pdfminer.six")))
    with zipfile.ZipFile(out / "pdfminer.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name in source.namelist():
            if name.startswith("pdfminer/cmap/"):
                continue  # 6 MB of tables for East Asian fonts without Unicode mapping
            z.writestr(name, source.read(name))
    with zipfile.ZipFile(out / "remeasure.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted((ROOT / "src" / "remeasure").glob("*.py")):
            z.write(path, f"remeasure/{path.name}")


def numbers(out: Path) -> None:
    results = ROOT / "evals" / "results"
    rows = []
    for group in ("known", "unseen", "lines"):
        r = json.loads((results / f"{group}.json").read_text())[group]
        rows.append(dict(group=group, pairs=r["pairs"], changes=r["changes"], missed=r["missed"], diff=r["naive_missed"],
                         wrong=r["false_items"] if group != "lines" else None))  # fmt: skip
    n = json.loads((results / "nist.json").read_text())
    rows.append(dict(group="nist", pairs=n["edited"], changes=n["edited"], missed=n["edited"] - n["found"], diff=n["edited"], wrong=None))
    claude = json.loads((results / "claude-opus.json").read_text())
    (out / "numbers.json").write_text(json.dumps(dict(rows=rows, claude=claude)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "site")
    out = ap.parse_args().out
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "web", out)
    vendor = out / "vendor"
    vendor.mkdir()
    pyodide(vendor / "pyodide")
    pdfjs(vendor / "pdfjs")
    python_code(vendor)
    numbers(out)
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
    from evals.demo import build

    build(out / "demo")
    (out / ".nojekyll").touch()
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) / 1e6
    print(f"{out}: {size:.1f} MB")


if __name__ == "__main__":
    main()
