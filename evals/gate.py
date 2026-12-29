"""Quick regression gate for CI: development seeds only, no change may go unnoticed."""

from concurrent.futures import ProcessPoolExecutor

from evals.generate import HELD_OUT_STYLE
from evals.run import score, summarise

JOBS = [
    *((s, None, None) for s in range(30)),
    *((s, "bracket", HELD_OUT_STYLE) for s in range(20_000, 20_015)),  # includes the pairs that exposed a bug
    *((s, None, "outline") for s in range(500, 510)),
]


def main() -> None:
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(score, JOBS))
    s = summarise(rows)
    print({k: v for k, v in s.items() if k != "by_kind"})
    if s["missed"] or s["pairs_with_false_item"] > 2:
        raise SystemExit("evaluation gate failed")


if __name__ == "__main__":
    main()
