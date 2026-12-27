"""
Time one recommendation request end to end, cold and warm, with a profile.

Run: python -m series_architect.evaluation.profile_request
"""

from __future__ import annotations

import cProfile
import io
import pstats
import time

from series_architect.evaluation.offline import load_catalog, load_showcase
from series_architect.recommender import features, service


def main() -> None:
    catalog = load_catalog()
    features.preload_series_data(catalog)
    likes = load_showcase(catalog)["Aviel's 19 (2026-12-26)"]
    ratings = [(tid, 1, False) for tid in likes]
    features.clear_cache()

    print("=== PROFILE ===")
    for label in ("cold (empty cache)", "warm"):
        started = time.perf_counter()
        prof = cProfile.Profile()
        prof.enable()
        picks = service.get_recommendations(ratings, top_n=15)
        prof.disable()
        print(f"\n### {label}: {time.perf_counter() - started:.2f} s, {len(picks)} picks\n")
        buf = io.StringIO()
        pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(25)
        print("```\n" + buf.getvalue()[-6000:] + "\n```")
    print("=== END PROFILE ===")


if __name__ == "__main__":
    main()
