"""Command line: run the matrix, gate a candidate, write the report.

python -m navval run    --releases releases/*.json --seeds 1-5 --drives 200 --out results
python -m navval gate   --db results/nav.db --baseline v1-baseline --candidate v3-flat-speed
python -m navval report --db results/nav.db --baseline v1-baseline --out results
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def parse_seeds(text: str) -> list[int]:
    if "-" in text:
        a, b = text.split("-")
        return list(range(int(a), int(b) + 1))
    return [int(x) for x in text.split(",")]


def format_gate(res) -> str:
    lines = [f"{res.candidate} vs {res.baseline} over seeds {res.seeds}: {'PASS' if res.passed else 'FAIL'}"]
    for v in res.verdicts:
        mark = {
            "regression": "REGRESSION",
            "improvement": "improved",
            "ok": "ok",
            "warn": f"review: worse on {v.worse_seeds}/{v.n_seeds} days, within noise",
        }[v.verdict]
        lines.append(
            f"  {v.spec.label:<40} {v.base_median:9.2f} -> {v.cand_median:9.2f} {v.spec.unit:<5} "
            f"(baseline MAD {v.base_mad:.2f})  {mark}"
        )
    for p in res.data_quality:
        lines.append(f"  DATA QUALITY: {p}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="navval")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--map", default=str(HERE / "data" / "monaco.osm.pbf"))
    r.add_argument("--releases", nargs="+", required=True)
    r.add_argument("--seeds", default="1-5")
    r.add_argument("--drives", type=int, default=200)
    r.add_argument("--out", default="results")
    r.add_argument("--workers", type=int, default=2)
    gt = sub.add_parser("gate")
    gt.add_argument("--db", required=True)
    gt.add_argument("--baseline", required=True)
    gt.add_argument("--candidate", required=True)
    rp = sub.add_parser("report")
    rp.add_argument("--db", required=True)
    rp.add_argument("--baseline", required=True)
    rp.add_argument("--map", default=str(HERE / "data" / "monaco.osm.pbf"))
    rp.add_argument("--out", default="results")
    args = ap.parse_args(argv)

    if args.cmd == "run":
        from .runner import run_matrix

        db = run_matrix(args.map, args.releases, parse_seeds(args.seeds), args.drives, args.out, args.workers)
        print(f"wrote {db}")
        return 0
    from .store import Store

    store = Store(args.db)
    if args.cmd == "gate":
        from .gate import gate

        res = gate(store, args.baseline, args.candidate)
        print(format_gate(res))
        return 0 if res.passed else 1
    from .report import write_report

    path = write_report(store, args.baseline, args.map, args.out)
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
