"""
Series Architect - Offline evaluation

Measures recommendation quality on the real catalog, so every algorithm
change can be compared before and after on the same test set.

Ground truth comes from TMDB's "recommendations" for a seed series: shows
that people who watched the seed also watched. For each seed we keep the
recommendations that are in our catalog, give some of them to the engine as
likes, hide the rest, and check how many hidden ones come back in our top N.

Two kinds of test profile:
  * single taste: 10 likes from one seed's group
  * mixed taste:  5 likes from each of two seeds in different genres; this is
    where averaging over all likes is expected to struggle

Metrics (higher is better unless noted):
  * recall@N   share of hidden targets found in the top N
  * hit@N      share of profiles with at least one target in the top N
  * ndcg@N     like recall, but rewards targets ranked higher
  * mixed: balance  share of mixed profiles whose top N contains targets
                    from both tastes
  * list similarity  mean pairwise similarity inside each top N (lower =
                     more varied list)
  * coverage   distinct series recommended across all profiles / catalog
  * score spread  top score minus Nth score (informational)
  * sub-genre purity  separate profiles of 9 likes from one sub-genre of
                      "Sci-Fi & Fantasy" (e.g. only fantasy); share of the
                      top N in that sub-genre. Labels come from keywords
                      (recommender/subgenres.py), so read it alongside recall,
                      which has independent ground truth.

A ranking prior can follow: +q<boost>b<penalty> (quality boost, low-binge
penalty; recommender/quality.py), e.g. blend50~hybrid+q0b0 for none. Without
it the production values apply. Extra metrics: award winners, low-binge
series and mean quality in the top N.

Flags can follow with "!": !qlang<w> (language-relative quality share),
!pcap (proportional sub-genre caps, as in
production when SUBGENRE_CAP = "proportional"), !kwtop10 (old keyword similarity on 10 arbitrary
keywords instead of IDF over all keywords), !embzero (embeddings off, which
is how production ran until 2026-12-26 because preloaded series had none),
!embhalf (old (cos+1)/2 scale), !cap<N> (at most N picks per leading
sub-genre). Broad profiles: 20 likes from four different tastes.
Showcase profiles from docs/eval/showcase.json are printed title by title.

Variant syntax: aggregation[@weights][~mode], where mode is tmdb (raw TMDB
genres), sfsplit (TMDB with Sci-Fi & Fantasy split), hybrid (sfsplit plus
the sub-genre feature) or empty (IMDb-style main genres and sub-genres),
e.g. blend50~sfsplit or blend50@sub10~hybrid. The sub-genre feature only
counts when the weights give it a share (presets sub10, sub15, ...).

Usage:
    python -m series_architect.evaluation.offline --variants mean,top3
"""

import argparse
import json
import logging
import math
import random
import time
from itertools import combinations
from pathlib import Path

import requests

from series_architect.db import fetch_all
from series_architect.etl.tmdb import tmdb_headers
from series_architect.recommender import features, quality
from series_architect.recommender.constants import QUALITY_LANGUAGE_WEIGHT
from series_architect.recommender.features import (
    calculate_weighted_similarity,
    get_series_data,
    get_series_genres,
    get_series_tag_subgenres,
    preload_series_data,
)
from series_architect.recommender.similarity import (
    aggregate_similarities,
    cap_by_subgenre,
    diversify_by_taste,
    proportional_caps,
)
from series_architect.recommender.taxonomy import SUBGENRE_BY_SLUG

logger = logging.getLogger(__name__)

TOP_N = 15
LIKES_PER_PROFILE = 10
MIN_GROUP_SIZE = 8  # seed + at least 7 catalog recommendations
SEED_POOL = 200  # most popular series considered as seeds
MIXED_PROFILES = 60
BROAD_PROFILES = 40  # 4 seeds x 5 likes = a varied 20-like profile
RANDOM_SEED = 7
SUBGENRE_PROFILES = 4  # per sub-genre
SUBGENRE_LIKES = 9
SUBGENRE_MIN_SERIES = 15


# ---------------------------------------------------------------- data


def load_catalog() -> list[int]:
    rows = fetch_all("SELECT tmdb_id FROM series WHERE embedding IS NOT NULL ORDER BY popularity DESC")
    return [r[0] for r in rows]


def tmdb_recommendations(tmdb_id: int) -> list[int]:
    ids: list[int] = []
    for page in (1, 2):
        try:
            r = requests.get(
                f"https://api.themoviedb.org/3/tv/{tmdb_id}/recommendations",
                headers=tmdb_headers(),
                params={"language": "en-US", "page": page},
                timeout=15,
            )
            r.raise_for_status()
            ids += [x["id"] for x in r.json().get("results", [])]
        except Exception:
            logger.warning("TMDB recommendations failed for %s", tmdb_id)
            break
        time.sleep(0.05)
    return ids


def build_groups(catalog: list[int]) -> dict[int, list[int]]:
    """seed -> [seed, recs in catalog...] (ordered by TMDB rank)."""
    in_catalog = set(catalog)
    groups = {}
    for seed in catalog[:SEED_POOL]:
        recs = [x for x in tmdb_recommendations(seed) if x in in_catalog and x != seed]
        if len(recs) + 1 >= MIN_GROUP_SIZE:
            groups[seed] = [seed, *recs]
    return groups


HEBREW_SEED_POOL = 120
HEBREW_MIN_GROUP = 6  # Hebrew series have short recommendation lists


def build_hebrew_profiles(catalog: list[int]) -> list[dict]:
    """Single-taste profiles seeded by the most popular Hebrew series.

    The main test set is built from the 200 most popular series, which are
    almost all English, so Hebrew series were barely tested.
    """
    in_catalog = set(catalog)
    hebrew = [c for c in catalog if (get_series_data(c) or {}).get("original_language") == "he"]
    profiles = []
    for seed in hebrew[:HEBREW_SEED_POOL]:
        recs = [x for x in tmdb_recommendations(seed) if x in in_catalog and x != seed]
        group = [seed, *recs]
        if len(group) < HEBREW_MIN_GROUP:
            continue
        likes = group[: max(3, len(group) // 2)]
        targets = [x for x in group if x not in likes]
        profiles.append({"kind": "hebrew", "seeds": [seed], "likes": likes, "targets": [targets]})
    return profiles


def primary_genre(tmdb_id: int) -> str | None:
    # Raw TMDB genres, so the test set is the same for every genre model.
    saved = features.subgenres_enabled, features.taxonomy_enabled
    features.subgenres_enabled = features.taxonomy_enabled = False
    try:
        genres = sorted(get_series_genres(tmdb_id) or [])
    finally:
        features.subgenres_enabled, features.taxonomy_enabled = saved
    return genres[0] if genres else None


def build_subgenre_profiles(catalog: list[int]) -> list[dict]:
    """Profiles of 9 likes that share one sub-genre (taxonomy tags)."""
    rng = random.Random(RANDOM_SEED)
    profiles = []
    for slug, sub in SUBGENRE_BY_SLUG.items():
        members = [c for c in catalog if slug in get_series_tag_subgenres(c)]
        if len(members) < SUBGENRE_MIN_SERIES:
            continue
        for _ in range(SUBGENRE_PROFILES):
            profiles.append(
                {"subgenre": slug, "name": sub.name, "likes": rng.sample(members, SUBGENRE_LIKES)}
            )
    return profiles


def build_profiles(groups: dict[int, list[int]]) -> list[dict]:
    rng = random.Random(RANDOM_SEED)
    profiles = []

    # Single taste: first 10 of the group as likes (seed first), rest hidden.
    for seed, group in groups.items():
        likes = (
            group[:LIKES_PER_PROFILE] if len(group) > LIKES_PER_PROFILE + 2 else group[: len(group) // 2 + 1]
        )
        targets = [x for x in group if x not in likes]
        if targets:
            profiles.append({"kind": "single", "seeds": [seed], "likes": likes, "targets": [targets]})

    # Mixed taste: two seeds with different primary genres, 5 likes each.
    seeds = list(groups)
    pairs = [(a, b) for a, b in combinations(seeds, 2) if primary_genre(a) != primary_genre(b)]
    rng.shuffle(pairs)
    for a, b in pairs:
        if len([p for p in profiles if p["kind"] == "mixed"]) >= MIXED_PROFILES:
            break
        half = LIKES_PER_PROFILE // 2
        likes_a, likes_b = groups[a][:half], groups[b][:half]
        likes = likes_a + [x for x in likes_b if x not in likes_a]
        ta = [x for x in groups[a][half:] if x not in likes]
        tb = [x for x in groups[b][half:] if x not in likes]
        if ta and tb:
            profiles.append(
                {"kind": "mixed", "seeds": [a, b], "likes": likes, "likes_a": likes_a, "targets": [ta, tb]}
            )

    # Broad taste: four seeds with four different primary genres, 5 likes each,
    # like a visitor who likes 20 varied shows.
    rng.shuffle(seeds)
    for _ in range(BROAD_PROFILES * 20):
        if len([p for p in profiles if p["kind"] == "broad"]) >= BROAD_PROFILES:
            break
        chosen = rng.sample(seeds, 4)
        if len({primary_genre(s) for s in chosen}) < 4:
            continue
        likes, targets = [], []
        for s in chosen:
            likes += [x for x in groups[s][:5] if x not in likes]
        for s in chosen:
            targets.append([x for x in groups[s][5:] if x not in likes])
        if all(targets):
            profiles.append({"kind": "broad", "seeds": chosen, "likes": likes, "targets": targets})
    return profiles


# ---------------------------------------------------------------- scoring


# Alternative feature weights to try (each sums to 1.0)
_REST = {"year_proximity": 0.08, "origin_country": 0.06, "popularity": 0.03}
_SMALL = {"content_rating": 0.015, "number_of_seasons": 0.015}
WEIGHT_PRESETS = {
    # Production weights before the sub-genre feature (2026-12-24, first round)
    "v2": {"genres": 0.20, "subgenres": 0.0, "keywords": 0.45, "embedding": 0.15, **_REST, **_SMALL},
    # Production weights before co-watch (2026-12-24, third round)
    "v3": {"genres": 0.15, "subgenres": 0.10, "keywords": 0.40, "embedding": 0.15, **_REST, **_SMALL},
    # Co-watch presets (weights sum to 1.0)
    "cw15": {
        "genres": 0.12,
        "subgenres": 0.08,
        "cowatch": 0.15,
        "keywords": 0.30,
        "embedding": 0.15,
        **_REST,
        **_SMALL,
    },
    "cw25": {
        "genres": 0.10,
        "subgenres": 0.07,
        "cowatch": 0.25,
        "keywords": 0.25,
        "embedding": 0.13,
        **_REST,
        **_SMALL,
    },
    "cw35": {
        "genres": 0.08,
        "subgenres": 0.06,
        "cowatch": 0.35,
        "keywords": 0.20,
        "embedding": 0.11,
        **_REST,
        **_SMALL,
    },
    "cw50": {
        "genres": 0.06,
        "subgenres": 0.04,
        "cowatch": 0.50,
        "keywords": 0.12,
        "embedding": 0.08,
        **_REST,
        **_SMALL,
    },
    "e25": {"genres": 0.15, "subgenres": 0.10, "keywords": 0.30, "embedding": 0.25, **_REST, **_SMALL},
    "e35": {"genres": 0.12, "subgenres": 0.08, "keywords": 0.25, "embedding": 0.35, **_REST, **_SMALL},
    "e30ctx": {
        "genres": 0.15,
        "subgenres": 0.10,
        "keywords": 0.30,
        "embedding": 0.30,
        "year_proximity": 0.06,
        "origin_country": 0.03,
        "popularity": 0.03,
        **_SMALL,
    },
    "sub05": {"genres": 0.20, "subgenres": 0.05, "keywords": 0.40, "embedding": 0.15, **_REST, **_SMALL},
    "sub10": {"genres": 0.15, "subgenres": 0.10, "keywords": 0.40, "embedding": 0.15, **_REST, **_SMALL},
    "sub15": {"genres": 0.15, "subgenres": 0.15, "keywords": 0.35, "embedding": 0.15, **_REST, **_SMALL},
    "sub20": {"genres": 0.15, "subgenres": 0.20, "keywords": 0.30, "embedding": 0.15, **_REST, **_SMALL},
    "g25s10": {"genres": 0.25, "subgenres": 0.10, "keywords": 0.35, "embedding": 0.10, **_REST, **_SMALL},
    # The weights before tuning, kept as the baseline: run "mean@v1,blend50"
    "v1": {
        "embedding": 0.30,
        "genres": 0.20,
        "keywords": 0.20,
        "year_proximity": 0.10,
        "origin_country": 0.08,
        "popularity": 0.06,
        "content_rating": 0.03,
        "number_of_seasons": 0.03,
    },
    "emb50": {
        "embedding": 0.50,
        "genres": 0.15,
        "keywords": 0.15,
        "year_proximity": 0.08,
        "origin_country": 0.05,
        "popularity": 0.04,
        "content_rating": 0.015,
        "number_of_seasons": 0.015,
    },
    "kw35": {
        "embedding": 0.25,
        "genres": 0.20,
        "keywords": 0.35,
        "year_proximity": 0.08,
        "origin_country": 0.06,
        "popularity": 0.03,
        "content_rating": 0.015,
        "number_of_seasons": 0.015,
    },
    "kw45": {
        "embedding": 0.15,
        "genres": 0.20,
        "keywords": 0.45,
        "year_proximity": 0.08,
        "origin_country": 0.06,
        "popularity": 0.03,
        "content_rating": 0.015,
        "number_of_seasons": 0.015,
    },
    "kw40g25": {
        "embedding": 0.20,
        "genres": 0.25,
        "keywords": 0.40,
        "year_proximity": 0.06,
        "origin_country": 0.06,
        "popularity": 0.0,
        "content_rating": 0.015,
        "number_of_seasons": 0.015,
    },
    "kw35nopop": {
        "embedding": 0.25,
        "genres": 0.22,
        "keywords": 0.35,
        "year_proximity": 0.08,
        "origin_country": 0.07,
        "popularity": 0.0,
        "content_rating": 0.015,
        "number_of_seasons": 0.015,
    },
    "content": {
        "embedding": 0.35,
        "genres": 0.25,
        "keywords": 0.25,
        "year_proximity": 0.05,
        "origin_country": 0.05,
        "popularity": 0.0,
        "content_rating": 0.025,
        "number_of_seasons": 0.025,
    },
}


# Seeds' own TMDB recommendation lists are the ground truth, so the co-watch
# signal may not read them (filled in main()). Showcase profiles are not
# scored against that ground truth and use every list.
EVAL_BLOCKED: set[int] = set()

GENRE_MODES = {  # suffix -> (taxonomy_enabled, subgenres_enabled, tag_subgenres_enabled)
    "": (True, True, True),  # IMDb-style main genres + sub-genre feature
    "hybrid": (False, True, True),  # TMDB genres (Sci-Fi & Fantasy split) + sub-genre feature
    "sfsplit": (False, True, False),  # TMDB genres, Sci-Fi & Fantasy split (PR #20)
    "nosub": (False, True, False),  # old name of sfsplit
    "tmdb": (False, False, False),  # raw TMDB genres
}


class SimilarityCache:
    def __init__(self, weights=None, mode="", keyword_mode="idf", embedding_mode="cos", blocked=None):
        self.weights = weights
        self.blocked = blocked if blocked is not None else EVAL_BLOCKED
        self.flags = GENRE_MODES[mode]
        self.keyword_mode = keyword_mode
        self.embedding_mode = embedding_mode
        self._cache: dict[tuple[int, int], float] = {}

    def __call__(self, a: int, b: int) -> float:
        key = (a, b) if a < b else (b, a)
        if key not in self._cache:
            features.taxonomy_enabled, features.subgenres_enabled, features.tag_subgenres_enabled = self.flags
            features.keyword_mode = self.keyword_mode
            features.embedding_mode = self.embedding_mode
            features.cowatch_blocked = self.blocked
            self._cache[key] = calculate_weighted_similarity(a, b, self.weights)
        return self._cache[key]


def rank(
    likes: list[int], catalog: list[int], sim: SimilarityCache, method: str, prior=(None, None)
) -> list[tuple[int, float]]:
    """Variants: an aggregation (mean, top3, blend50, ...) or taste:<aggregation>:<threshold>.

    ``prior`` is (quality boost, low-binge penalty); None means the production value.
    """
    if method.startswith("taste:"):
        _, agg, thr = method.split(":")
        scored = rank(likes, catalog, sim, agg, prior)
        top = diversify_by_taste(scored, likes, TOP_N, sim, float(thr))
        top_ids = {c for c, _ in top}
        return top + [x for x in scored if x[0] not in top_ids]
    liked = set(likes)
    scored = [
        (c, aggregate_similarities([sim(c, like) for like in likes], method) * quality.prior(c, *prior))
        for c in catalog
        if c not in liked
    ]
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored


def top_of(ranked, cap=None):
    return [c for c, _ in (cap_by_subgenre(ranked, TOP_N, cap) if cap else ranked[:TOP_N])]


def evaluate(
    profiles: list[dict],
    catalog: list[int],
    sim: SimilarityCache,
    method: str,
    prior=(None, None),
    cap=None,
    proportional=False,
) -> dict:
    recalls, hits, ndcgs, spreads, list_sims, balanced = [], [], [], [], [], []
    awarded, low_binge, qualities = [], [], []
    seen = set()
    by_kind = {"single": [], "mixed": [], "broad": [], "hebrew": []}
    hebrew_share = []
    broad_balance, lead_share = [], []
    order = {s.slug: i for i, s in enumerate(SUBGENRE_BY_SLUG.values())}
    for p in profiles:
        ranked = rank(p["likes"], catalog, sim, method, prior)
        top = top_of(ranked, proportional_caps(p["likes"], TOP_N) if proportional else cap)
        leads = [min(get_series_tag_subgenres(c), key=lambda s: order.get(s, 99), default=None) for c in top]
        leads = [x for x in leads if x]
        lead_share.append(max((leads.count(x) for x in set(leads)), default=0) / TOP_N)
        seen.update(top)
        awarded.append(sum(quality.get(c)[2] > 0 for c in top) / TOP_N)
        low_binge.append(sum(quality.get(c)[1] for c in top) / TOP_N)
        qualities.append(sum(quality.get(c)[0] for c in top) / TOP_N)
        all_targets = {t for group in p["targets"] for t in group}
        found = [c for c in top if c in all_targets]
        recall = len(found) / len(all_targets)
        dcg = sum(1 / math.log2(i + 2) for i, c in enumerate(top) if c in all_targets)
        ideal = sum(1 / math.log2(i + 2) for i in range(min(len(all_targets), TOP_N)))
        recalls.append(recall)
        hits.append(1.0 if found else 0.0)
        ndcgs.append(dcg / ideal if ideal else 0.0)
        spreads.append(ranked[0][1] - ranked[TOP_N - 1][1])
        pairs = list(combinations(top, 2))
        list_sims.append(sum(sim(a, b) for a, b in pairs) / len(pairs))
        by_kind[p["kind"]].append(recall)
        if p["kind"] == "mixed":
            balanced.append(1.0 if all(any(c in set(g) for c in top) for g in p["targets"]) else 0.0)
        if p["kind"] == "hebrew":
            hebrew_share.append(
                sum((get_series_data(c) or {}).get("original_language") == "he" for c in top) / TOP_N
            )
        if p["kind"] == "broad":
            broad_balance.append(sum(any(c in set(g) for c in top) for g in p["targets"]) / len(p["targets"]))

    def avg(xs):
        return round(sum(xs) / len(xs), 4) if xs else None

    return {
        "variant": method,
        "profiles": len(profiles),
        f"recall@{TOP_N}": avg(recalls),
        f"recall@{TOP_N} single": avg(by_kind["single"]),
        f"recall@{TOP_N} mixed": avg(by_kind["mixed"]),
        f"recall@{TOP_N} broad (20 likes)": avg(by_kind["broad"]),
        "Hebrew share of picks": avg(hebrew_share),
        "broad: tastes represented": avg(broad_balance),
        "largest same-sub-genre share": avg(lead_share),
        f"hit@{TOP_N}": avg(hits),
        f"ndcg@{TOP_N}": avg(ndcgs),
        "mixed balance": avg(balanced),
        "list similarity (lower=varied)": avg(list_sims),
        "coverage": round(len(seen) / len(catalog), 4),
        "score spread": avg(spreads),
        "award winners in top N": avg(awarded),
        "low-binge in top N": avg(low_binge),
        "mean quality in top N": avg(qualities),
    }


def subgenre_purity(
    profiles: list[dict],
    catalog: list[int],
    sim: SimilarityCache,
    method: str,
    prior=(None, None),
    cap=None,
    proportional=False,
) -> dict:
    by_sub: dict[str, list[float]] = {}
    for p in profiles:
        top = top_of(
            rank(p["likes"], catalog, sim, method, prior),
            proportional_caps(p["likes"], TOP_N) if proportional else cap,
        )
        share = sum(p["subgenre"] in get_series_tag_subgenres(c) for c in top) / TOP_N
        by_sub.setdefault(p["name"], []).append(share)
    all_shares = [x for v in by_sub.values() for x in v]
    out = {"sub-genre purity": round(sum(all_shares) / len(all_shares), 4) if all_shares else None}
    out.update({f"purity {name}": round(sum(v) / len(v), 4) for name, v in sorted(by_sub.items())})
    return out


SHOWCASE_FILE = Path(__file__).resolve().parents[3] / "docs" / "eval" / "showcase.json"


def load_showcase(catalog: list[int]) -> dict[str, list[int]]:
    """Hand-written profiles (docs/eval/showcase.json) by title, for reading the picks."""
    if not SHOWCASE_FILE.exists():
        return {}
    by_title: dict[str, int] = {}
    for c in sorted(catalog, key=lambda c: -((get_series_data(c) or {}).get("popularity") or 0)):
        by_title.setdefault((_title(c) or "").lower(), c)
    out = {}
    for name, titles in json.loads(SHOWCASE_FILE.read_text()).items():
        ids = [by_title[t.lower()] for t in titles if t.lower() in by_title]
        missing = [t for t in titles if t.lower() not in by_title]
        if missing:
            logger.info("Showcase %s: not in catalog: %s", name, missing)
        out[name] = ids
    return out


def _title(tmdb_id: int) -> str | None:
    return (get_series_data(tmdb_id) or {}).get("title_en")


SUPER_LIKE_WEIGHTS = (1, 2, 3)


def super_like_shift(profiles, catalog, sim, method, prior=(None, None), proportional=True) -> str:
    """Mixed profiles with taste A's 5 likes super-liked (counted w times).

    How many of the 15 picks come from each taste's hidden shows, for w = 1
    (plain likes), 2 and 3. A super like should pull the picks toward A
    without losing B.
    """
    rows = ["| Super-like weight | Taste A hits in top 15 | Taste B hits | Recall (both) | Profiles |"]
    rows.append("| --- | --- | --- | --- | --- |")
    mixed = [p for p in profiles if p["kind"] == "mixed" and p.get("likes_a")]
    for w in SUPER_LIKE_WEIGHTS:
        hits_a, hits_b, recalls = [], [], []
        for p in mixed:
            rest = [x for x in p["likes"] if x not in p["likes_a"]]
            likes = p["likes_a"] * w + rest
            ranked = rank(likes, catalog, sim, method, prior)
            top = top_of(ranked, proportional_caps(likes, TOP_N) if proportional else None)
            ta, tb = set(p["targets"][0]), set(p["targets"][1])
            hits_a.append(sum(c in ta for c in top))
            hits_b.append(sum(c in tb for c in top))
            recalls.append((hits_a[-1] + hits_b[-1]) / min(len(ta | tb), TOP_N))
        n = len(mixed) or 1
        rows.append(
            f"| {w} | {sum(hits_a) / n:.2f} | {sum(hits_b) / n:.2f} | {sum(recalls) / n:.1%} | {len(mixed)} |"
        )
    return "\n".join(rows)


def _parse_prior(spec: str) -> tuple[float | None, float | None]:
    """'q0.1b0.15' -> (0.1, 0.15); '' -> production values; 'q0b0' -> no prior."""
    if not spec:
        return None, None
    q, _, b = spec.lstrip("q").partition("b")
    return float(q or 0), float(b or 0)


def to_markdown(results: list[dict]) -> str:
    keys = [k for k in results[0] if k != "variant"]
    head = "| metric | " + " | ".join(r["variant"] for r in results) + " |"
    sep = "| --- |" + " --- |" * len(results)
    rows = [f"| {k} | " + " | ".join(str(r[k]) for r in results) + " |" for k in keys]
    return "\n".join([head, sep, *rows])


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--variants", default="blend50@v3~hybrid!kwtop10!embzero+q0.15b0.15,blend50~hybrid!pcap"
    )
    parser.add_argument("--out", default="eval-results.json")
    args = parser.parse_args()

    catalog = load_catalog()
    logger.info("Catalog: %d series with embeddings", len(catalog))
    preload_series_data(catalog)
    groups = build_groups(catalog)
    profiles = build_profiles(groups)
    hebrew_profiles = build_hebrew_profiles(catalog)
    logger.info("Hebrew profiles: %d", len(hebrew_profiles))
    logger.info(
        "Profiles: %d single, %d mixed, %d broad (from %d seed groups)",
        sum(p["kind"] == "single" for p in profiles),
        sum(p["kind"] == "mixed" for p in profiles),
        sum(p["kind"] == "broad" for p in profiles),
        len(groups),
    )

    EVAL_BLOCKED.update(seed for p in profiles + hebrew_profiles for seed in p["seeds"])
    logger.info("Co-watch lists blocked for %d seeds", len(EVAL_BLOCKED))
    sub_profiles = build_subgenre_profiles(catalog)
    logger.info("Sub-genre profiles: %d", len(sub_profiles))

    showcase = load_showcase(catalog)
    showcase_out: dict[str, dict[str, list[str]]] = {}
    sims = {}
    results = []
    for variant in args.variants.split(","):
        variant = variant.strip()
        label = variant
        variant, *flags = variant.split("!")  # e.g. blend50~hybrid!kwtop10!cap3
        kw_mode = "top10" if "kwtop10" in flags else "idf"
        emb_mode = "zero" if "embzero" in flags else "half" if "embhalf" in flags else "cos"
        # !qlang<w>: language-relative quality share, e.g. !qlang0.5
        quality.language_weight = next(
            (float(f[5:]) for f in flags if f.startswith("qlang")), QUALITY_LANGUAGE_WEIGHT
        )
        cap = next((int(f[3:]) for f in flags if f.startswith("cap")), None)
        proportional = "pcap" in flags
        variant, _, prior_spec = variant.partition("+")  # e.g. blend50~hybrid+q0.1b0.15
        prior = _parse_prior(prior_spec)
        spec, _, mode = variant.partition("~")  # e.g. blend50@sub10~tmdb
        method, _, preset = spec.partition("@")
        key = (preset or None, mode, kw_mode, emb_mode)
        if key not in sims:
            sims[key] = SimilarityCache(
                WEIGHT_PRESETS[preset] if preset else None,
                mode=mode,
                keyword_mode=kw_mode,
                embedding_mode=emb_mode,
            )
        started = time.time()
        res = evaluate(profiles, catalog, sims[key], method, prior, cap, proportional)
        if hebrew_profiles:
            heb = evaluate(hebrew_profiles, catalog, sims[key], method, prior, cap, proportional)
            res[f"Hebrew seeds ({len(hebrew_profiles)}): recall@{TOP_N}"] = heb[f"recall@{TOP_N}"]
            res[f"Hebrew seeds: hit@{TOP_N}"] = heb[f"hit@{TOP_N}"]
            res["Hebrew seeds: Hebrew share of picks"] = heb["Hebrew share of picks"]
        res.update(subgenre_purity(sub_profiles, catalog, sims[key], method, prior, cap, proportional))
        res["variant"] = label
        results.append(res)
        show_key = key + ("open",)
        if show_key not in sims:
            sims[show_key] = SimilarityCache(
                WEIGHT_PRESETS[preset] if preset else None,
                mode=mode,
                keyword_mode=kw_mode,
                embedding_mode=emb_mode,
                blocked=set(),
            )
        for name, likes in showcase.items():
            ranked_show = rank(likes, catalog, sims[show_key], method, prior)
            top = top_of(ranked_show, proportional_caps(likes, TOP_N) if proportional else cap)
            showcase_out.setdefault(name, {})[label] = [_title(c) for c in top]
        logger.info("%s done in %.0fs", variant, time.time() - started)

    table = to_markdown(results)
    default_sim = next(iter(sims.values()))
    table += "\n\n### Super likes (mixed profiles, first variant)\n\n" + super_like_shift(
        profiles, catalog, default_sim, "blend50"
    )
    for name, by_variant in showcase_out.items():
        table += f"\n\n### Showcase: {name}\n\n" + "\n".join(
            f"- **{label}**: " + "; ".join(titles) for label, titles in by_variant.items()
        )
    print("\n=== EVAL RESULTS ===\n" + table + "\n=== END EVAL RESULTS ===")
    with open(args.out, "w") as f:
        json.dump({"results": results, "profiles": profiles}, f)


if __name__ == "__main__":
    main()
