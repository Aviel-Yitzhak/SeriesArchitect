"""
CLI for the offline evaluation.

    series-eval run --label baseline          # all profiles -> evaluation_results/<date>-<label>.json/.md
    series-eval run --label quick --no-loo    # skip leave-one-out (faster)
    series-eval run --label x --only sitcom kids
    series-eval compare OLD.json NEW.json
    series-eval validate                      # check profiles.json (no database needed)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from series_architect.evaluation import harness
from series_architect.logging_config import configure_logging


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="series-eval", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Evaluate the engine on the fixed profiles")
    run.add_argument("--label", required=True, help="Name for this run, e.g. 'baseline' or 'fix-embedding'")
    run.add_argument(
        "-k", type=int, default=harness.DEFAULT_K, help="List length to score (default: %(default)s)"
    )
    run.add_argument("--no-loo", action="store_true", help="Skip leave-one-out (about 8x faster)")
    run.add_argument("--only", nargs="+", metavar="PROFILE", help="Run only these profile ids")
    run.add_argument("--out", type=Path, default=harness.RESULTS_DIR, help="Output directory")

    cmp_ = sub.add_parser("compare", help="Show metric deltas between two result files")
    cmp_.add_argument("old", type=Path)
    cmp_.add_argument("new", type=Path)

    sub.add_parser("validate", help="Check profiles.json without touching the database")

    args = parser.parse_args(argv)

    if args.command == "validate":
        version, profiles = harness.load_profiles()
        errors = harness.validate_profiles(profiles)
        for e in errors:
            print(f"ERROR {e}")
        print(f"profiles v{version}: {len(profiles)} profiles, {len(errors)} problems")
        return 1 if errors else 0

    if args.command == "compare":
        old = json.loads(args.old.read_text(encoding="utf-8"))
        new = json.loads(args.new.read_text(encoding="utf-8"))
        print(harness.compare(old, new))
        return 0

    configure_logging()
    result = harness.run_evaluation(args.label, k=args.k, leave_one_out=not args.no_loo, only=args.only)
    json_path, md_path = harness.write_results(result, args.out)
    mean = result["aggregate"]["mean"]
    print(f"Done in {result['duration_s']}s -> {json_path.name}, {md_path.name}")
    for name in harness.SUMMARY_COLUMNS:
        if name in mean:
            print(f"  {name:<22} {harness._fmt(mean[name])}")
    print(f"  {'catalog_coverage@k':<22} {result['aggregate']['catalog_coverage@k']:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
