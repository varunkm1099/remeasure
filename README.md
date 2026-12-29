# Remeasure

**The drawing changed. What do you have to measure again?**

Remeasure compares two revisions of an engineering drawing (PDF). It lists the characteristics to verify again, keeps the balloon numbers, and checks whether parts you already measured still pass.

**[Try it in the browser](https://varunkm1099.github.io/remeasure/)** (English and German). Drawings are not uploaded: the Python package runs inside the page.

![Remeasure comparing two revisions of a bearing plate](docs/screenshot.png)

## The problem

A supplier receives revision B of a drawing. Before production continues, someone compares it with revision A by eye and decides which characteristics go into the partial (delta) first article inspection, and what happens to parts in stock. Some changes are easy to overlook:

- One line in the title block goes from `ISO 2768-m` to `ISO 2768-f`. No dimension looks different, yet every dimension without its own tolerance now has tighter limits.
- A hole appears that no dimension or note mentions.
- A view has moved, so an overlay of the two sheets shows differences everywhere.

## What you get

| Revision A | Revision B | Measured on A | Result |
|---|---|---|---|
| `Ø40 H8` | `Ø40 H7` | 40.031 | Tighter: 40 to 40.025. The existing part is **outside** the new limits. |
| `100` | `100` | 99.92 | Tighter through 2768-f: 99.85 to 100.15. Still passes. |
| `5 ±0.05` | `5 ±0.1` | 5.03 | Wider. Still passes. |
| | `⊥ 0.04 A` | | New characteristic, gets the next free number. |
| | *(small hole)* | | Drawn, but not explained by any listed change. Look at it. |

## How it works

1. **Read.** Dimensions, tolerances, fits, threads, roughness and geometric tolerances come from the PDF text, at any angle and with stacked deviations. A line that does not fit the grammar completely is kept as a note.
2. **Work out limits.** ISO 2768-1 for dimensions without a tolerance, ISO 286 for fits. Decimal arithmetic. Anything not in the tables is reported as not calculated.
3. **Pair.** Unchanged callouts show how far each view moved. All others are matched at that distance with an optimal assignment.
4. **Look.** A separate check compares the drawn lines. Ink that no listed change explains is marked for a person.

If a PDF has no readable dimensions (outlined text or a scan), Remeasure says so and only marks where something changed.

## How often does it miss a change?

The test drawings are generated, so every change is known exactly. "Missed" means that neither the list nor the visual check pointed to the change. The method was fixed before these drawings were scored.

| Test set | Pairs | Changes | Missed | Missed by a text diff | Wrong entries in the list | Marks on the drawing without a real change |
|---|---:|---:|---:|---:|---:|---:|
| Plates and shafts | 200 | 416 | **0** | 74 | 8 | 45 on 135 pairs |
| Flange: part family and font not used in development | 200 | 370 | **0** | 71 | 4 | 4 on 143 pairs |
| Dimensions drawn as lines (location of the change only) | 100 | 198 | **3** | 198 | – | 90 on 71 pairs |
| Real NIST drawings, one small stroke edited | 147 | 147 | **26** | 147 | – | 12 of 88 unedited sheets |

The last column counts only pairs whose part geometry did not change.

**The NIST result is the weak spot.** The edits are tiny, for example one stroke of a symbol. They can still matter: during development, one missed edit made a 0 look like a 5.

**A vision model does well here too.** Claude Opus 5.6 was given images of both revisions for the first 40 pairs and found all 82 of 82 visible changes; Haiku 5.5 found 81. If your drawings may go to an AI service, that is a good option. Remeasure is for drawings that must stay in-house, and it adds calculated limits, stock checks and the same answer every time.

An earlier version missed 18 unmentioned holes on the first part family I had held back. What caused it, and why that family was then replaced, is in [decision 9](docs/DECISIONS.md#9-a-shift-must-explain-a-whole-view).

Limits of this evidence: I wrote the generator, and generated drawings are cleaner than real ones. The NIST drawings are real, but the edits to them are artificial. I have not tested it on real revision pairs from a company.

## Use it from the command line

```bash
pip install "remeasure[cli] @ git+https://github.com/varunkm1099/remeasure"
remeasure revA.pdf revB.pdf --results measured.csv --csv plan.csv
```

`measured.csv` holds `balloon,value`. Leave it out on the first run; the page can save a template with the balloon numbers.

## Development

```bash
pip install -e ".[dev]"
pytest
python -m evals.run --split dev     # development seeds
python -m evals.run --split test    # the published numbers, about 10 minutes
python scripts/build_site.py        # the website, in site/
```

CI runs the tests and a small evaluation that fails if any change goes unnoticed, then publishes the page. The reasons behind the design, including what went wrong, are in [docs/DECISIONS.md](docs/DECISIONS.md).

## Not included

It does not produce AS9102 or VDA forms, read values from scans, or decide what your customer requires. It prepares that decision.

MIT licence. pdf.js (Apache 2.0), Pyodide (MPL 2.0) and pdfminer.six (MIT) are bundled with the website. The fonts in `evals/fonts` have their own licences next to them. All example drawings are generated.
