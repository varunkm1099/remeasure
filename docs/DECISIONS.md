# Decisions

Each entry says what was chosen, what the evidence was, and what it costs.

## 1. Revision comparison, not another ballooning tool
Several commercial products and at least three open-source projects already number the callouts on a drawing. The step after that is less served: after a revision, which characteristics belong in the partial first article inspection, and do parts already measured still pass?

## 2. No OCR for values
On two NIST test drawings, RapidOCR read `Ø20 +0.05` as `020+0.05` with a confidence of 0.99 and dropped some stacked tolerances. A wrong value that looks certain is the worst result this tool could produce. When a sheet has no text layer, the tool says so and only marks where something changed.
**Cost:** on scans the user reads the values.

## 3. Two independent checks
The text check knows what a change means but only sees text. The visual check sees everything drawn but knows nothing about meaning. Ink that no listed change explains is shown to the user. This finds geometry nobody mentioned, outlined text, and PDFs whose text layer does not match what is printed (`test_text_layer_that_lies_is_caught`).

## 4. Full-line grammar instead of searching for numbers
A line becomes a characteristic only if all of it matches. Everything else is kept as a note, and changed notes are listed. One test exists because `2026-12-01` was once read as 2026 with two deviations.

## 5. Derived limits
`100` without a tolerance has limits through ISO 2768-1. Going from class m to f changes one line in the title block and many limits on the sheet; a plain text comparison sees only the line. Combinations missing from the tables return "not calculated". Angles are one of them, because their tolerance depends on the leg length, which the text does not give.

## 6. Matching through neighbours
Views move between revisions. Callouts with unchanged text vote for the shifts on the sheet, and each callout is expected where the shift of its neighbours puts it. An assignment algorithm then pairs all of them at once. This keeps two dimensions apart that swapped values.

## 7. 3 pixels per point
Measured on 30 development pairs with outlined text. At 2 px/pt the weakest real changes left 4 to 6 unexplained pixels, and 22 of 805 untouched callouts left just as many. At 3 px/pt every real change left at least 16, and 13 of 805 untouched callouts reached the threshold of 14.
**Cost:** 2.25 times the pixels. Very large sheets run at lower resolution, with a warning.

## 8. Ink is relative to its background
The first version used fixed grey levels. NIST models are drawn on a coloured fill, which counted as ink and "explained" everything on top of it. This only showed up on real drawings.

## 9. A shift must explain a whole view
The first held-out part family (bracket) had 18 misses. A small hole nobody mentioned had the same size as an existing tapped hole, so the search for moved views took it for a moved view. A shift found in the pixels now has to explain at least 1200 pixels. Since the bracket had been used to find the bug, a new family (flange) with a new font and fresh seeds replaced it as the unseen set.

## 10. No language model in the product
Claude Opus 5.6 was given both drawings as images for 40 test pairs and found all 82 visible changes, with 2 entries not in the answer key; Haiku 5.5 found 81. So a vision model is a good way to compare drawings where they may leave the company. Remeasure covers the other case, and adds exact limits, stock checks, positions on the sheet and a repeatable answer. Combining both is a sensible next step: the visual check finds the place, a model that is allowed to see it reads the value.

## 11. One code base for the command line and the browser
The page runs the Python package through Pyodide, so tests and evaluation cover what visitors use.
**Cost:** about 20 MB on first use. The example is precomputed and shows at once.
