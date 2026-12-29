"""Baseline: give both drawings to Claude as images and ask what changed.

Uses the Claude Code CLI in headless mode. Only synthetic drawings are sent. Answers are cached in
evals/results/claude, so the scoring can be repeated without calling the model again.

    python -m evals.claude_baseline --model opus --n 20
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from evals.generate import make_pair
from remeasure.parse import normalise
from remeasure.raster import render_grey

CACHE = Path(__file__).parent / "results" / "claude"
PROMPT = """You are a quality engineer. {old} is revision A of an engineering drawing and {new} is revision B.
Read both images. {crops}List every change that matters for inspection: changed, added or removed dimensions, tolerances, fits,
threads, geometric tolerances, datums, surface finish, counts, notes, material, general tolerance class, and changed
part geometry. Views may have been moved on the sheet; that alone is not a change. Ignore revision letter and date.
Answer with JSON only: a list of objects {{"old": "<text on A or null>", "new": "<text on B or null>", "what": "<short>"}}.
An empty list means no change."""


def ask(seed: int, model: str) -> list[dict]:
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / f"{model}-{seed}.json"
    if cached.exists():
        return json.loads(cached.read_text(encoding="utf8"))
    pair = make_pair(seed)
    with tempfile.TemporaryDirectory() as tmp:
        for name, data in (("revA", pair.old), ("revB", pair.new)):
            img = Image.fromarray(render_grey(data, 3.0)[0])
            img.save(f"{tmp}/{name}.png")
            w, h = img.size  # the model sees large images scaled down, so it also gets four quarters
            for i, (x, y) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
                box = (int(x * w * 0.47), int(y * h * 0.47), int(x * w * 0.47 + w * 0.53), int(y * h * 0.47 + h * 0.53))
                img.crop(box).save(f"{tmp}/{name}_part{i + 1}.png")
        prompt = PROMPT.format(
            old="revA.png", new="revB.png",
            crops="revA_part1..4.png and revB_part1..4.png are enlarged quarters; read those too. ",
        )  # fmt: skip
        done = subprocess.run(
            ["claude", "-p", "--model", model, "--output-format", "json", "--allowedTools", "Read"],
            input=prompt, capture_output=True, text=True, encoding="utf8", cwd=tmp, timeout=600,
        )  # fmt: skip
    reply = json.loads(done.stdout)
    if reply.get("is_error"):
        raise RuntimeError(reply.get("result"))
    found = re.search(r"\[.*\]", reply["result"], re.DOTALL)
    answer = json.loads(found[0])
    cached.write_text(json.dumps(answer, ensure_ascii=False, indent=1), encoding="utf8")
    return answer


def squash(text) -> str:
    return re.sub(r"\s+", "", normalise(str(text or ""))).lower()


def score(seed: int, answer: list[dict]) -> dict:
    """Generous to the model: a change counts as found if its old or new value appears in any entry."""
    pair = make_pair(seed)
    said = [(squash(a.get("old")), squash(a.get("new")), squash(a.get("what"))) for a in answer]
    rows, used = [], set()
    for t in pair.truth:
        if t.kind == "general" and not t.key.startswith("_"):
            continue  # derived limits: do not ask the model for them, count only the class itself
        hit = None
        if t.key == "_secret":
            words = ("geometr", "hole", "circle", "feature", "contour")
            hit = next((i for i, s in enumerate(said) if any(w in s[2] for w in words) and i not in used), None)
        elif t.key.startswith("_"):
            want = "2768" if t.kind == "general" else squash(t.text)[-8:]
            hit = next((i for i, s in enumerate(said) if any(want in x for x in s)), None)
        else:
            old, new = (squash(x) for x in (pair.labels_old.get(t.key), pair.labels_new.get(t.key)))
            hit = next((i for i, s in enumerate(said) if (not old or _in(old, s[0])) and (not new or _in(new, s[1]))), None)
        if hit is not None:
            used.add(hit)
        rows.append(dict(kind=t.kind, key=t.key, found=hit is not None))
    return dict(seed=seed, truth=rows, extra=[answer[i] for i in range(len(answer)) if i not in used])


def _in(label_text: str, said: str) -> bool:
    return all(p in said for p in label_text.split("|"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="opus")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    seeds = range(10_000, 10_000 + a.n)  # the first pairs of the test set

    def job(seed):
        try:
            return score(seed, ask(seed, a.model))
        except Exception as err:  # one failed call must not discard the others
            print("failed", seed, repr(err)[:200])

    with ThreadPoolExecutor(a.workers) as pool:
        rows = [r for r in pool.map(job, seeds) if r]
    changes = [t for r in rows for t in r["truth"]]
    out = dict(model=a.model, pairs=len(rows), changes=len(changes), found=sum(t["found"] for t in changes),
               missed=sum(not t["found"] for t in changes), extra=sum(len(r["extra"]) for r in rows),
               pairs_with_miss=sum(any(not t["found"] for t in r["truth"]) for r in rows))  # fmt: skip
    print(json.dumps(out, indent=1))
    for r in rows:
        miss = [(t["kind"], t["key"]) for t in r["truth"] if not t["found"]]
        if miss or r["extra"]:
            print(ascii((r["seed"], miss, r["extra"])))
    (CACHE.parent / f"claude-{a.model}.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
