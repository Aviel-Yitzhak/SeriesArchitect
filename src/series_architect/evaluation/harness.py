"""
Repeatable offline evaluation of the recommendation engine.

Runs every fixed profile in ``profiles.json`` through the *public* engine API
(``service.get_recommendations``), the same way the web route calls it, and
scores the full ranking against hand-curated ground truth. Results are written
as JSON (for ``compare``) plus a Markdown report.

    series-eval run --label baseline
    series-eval compare evaluation_results/a.json evaluation_results/b.json
"""

from __future__ import annotations

import hashlib
import json
import logging
import statistics
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from series_architect import db
from series_architect.config import PROJECT_ROOT
from series_architect.evaluation import metrics as m
from series_architect.recommender import constants, features, service

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
PROFILES_PATH = Path(__file__).with_name("profiles.json")
RESULTS_DIR = PROJECT_ROOT / "evaluation_results"
DEFAULT_K = 15  # what the web UI shows (web.routes.RECOMMENDATIONS_COUNT)
DEEP_K = 50

FEATURE_FUNCS: dict[str, Callable[[int, int], float]] = {
    "genres": features.calculate_genres_similarity,
    "keywords": features.calculate_keywords_similarity,
    "embedding": features.calculate_embedding_similarity,
    "year_proximity": features.calculate_year_proximity,
    "origin_country": features.calculate_origin_country_similarity,
    "popularity": features.calculate_popularity_similarity,
    "content_rating": features.calculate_content_rating_similarity,
    "number_of_seasons": features.calculate_seasons_similarity,
}

# Metric name -> +1 if higher is better, -1 if lower is better, 0 if descriptive only.
METRIC_DIRECTION = {
    "recall@k": 1,
    "recall@50": 1,
    "ndcg@k": 1,
    "mrr": 1,
    "hit@k": 1,
    "avoid@k": -1,
    "loo_hit@k": 1,
    "loo_hit@50": 1,
    "loo_mrr": 1,
    "genre_match@k": 1,
    "language_match@k": 1,
    "diversity@k": 0,
    "popularity_pct@k": 0,
    "excluded_by_dislikes": 0,
    "latency_ms": -1,
}


# =====================================
# Profiles
# =====================================


@dataclass(frozen=True)
class Profile:
    id: str
    description: str
    likes: tuple[int, ...]
    dislikes: tuple[int, ...]
    relevant: tuple[int, ...]
    avoid: tuple[int, ...]

    def ratings(self, drop: int | None = None) -> list[tuple[int, int, bool]]:
        """The profile as engine input. Production never sends anchors, so neither do we."""
        likes = [(i, constants.RATING_LIKE, False) for i in self.likes if i != drop]
        dislikes = [(i, constants.RATING_DISLIKE, False) for i in self.dislikes]
        return likes + dislikes


def load_profiles(path: Path = PROFILES_PATH) -> tuple[int, list[Profile]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    profiles = [
        Profile(
            id=p["id"],
            description=p["description"],
            likes=tuple(p["likes"]),
            dislikes=tuple(p["dislikes"]),
            relevant=tuple(p["relevant"]),
            avoid=tuple(p["avoid"]),
        )
        for p in data["profiles"]
    ]
    return data["version"], profiles


def validate_profiles(profiles: list[Profile], catalog_ids: set[int] | None = None) -> list[str]:
    """Return a list of problems (empty = valid). Pass ``catalog_ids`` to also check ids exist."""
    errors: list[str] = []
    seen: set[str] = set()
    for p in profiles:
        if p.id in seen:
            errors.append(f"{p.id}: duplicate profile id")
        seen.add(p.id)

        groups = {"likes": p.likes, "dislikes": p.dislikes, "relevant": p.relevant, "avoid": p.avoid}
        for name, ids in groups.items():
            if len(set(ids)) != len(ids):
                errors.append(f"{p.id}: duplicate ids in {name}")
            if not ids:
                errors.append(f"{p.id}: {name} is empty")
        names = list(groups)
        for i, a in enumerate(names):
            for b in names[i + 1 :]:
                overlap = set(groups[a]) & set(groups[b])
                if overlap:
                    errors.append(f"{p.id}: {sorted(overlap)} in both {a} and {b}")

        # Leave-one-out removes one like; the engine must still accept the profile.
        if len(p.likes) - 1 < constants.MIN_LIKES:
            errors.append(f"{p.id}: needs at least {constants.MIN_LIKES + 1} likes for leave-one-out")
        if len(p.likes) + len(p.dislikes) - 1 < constants.MIN_TOTAL_RATINGS:
            errors.append(
                f"{p.id}: needs at least {constants.MIN_TOTAL_RATINGS + 1} ratings for leave-one-out"
            )

        if catalog_ids is not None:
            missing = sorted(set().union(*groups.values()) - catalog_ids)
            if missing:
                errors.append(f"{p.id}: not in catalog: {missing}")
    return errors


# =====================================
# Catalog snapshot
# =====================================


@dataclass
class Catalog:
    title: dict[int, str] = field(default_factory=dict)
    language: dict[int, str | None] = field(default_factory=dict)
    popularity: dict[int, float | None] = field(default_factory=dict)
    genres: dict[int, set[int]] = field(default_factory=dict)
    keyword_count: dict[int, int] = field(default_factory=dict)
    has_embedding: set[int] = field(default_factory=set)
    has_overview: set[int] = field(default_factory=set)
    has_seasons: set[int] = field(default_factory=set)

    @property
    def ids(self) -> set[int]:
        return set(self.title)

    def fingerprint(self) -> dict[str, Any]:
        n = len(self.title) or 1
        by_lang: dict[str, int] = {}
        kw_by_lang: dict[str, int] = {}
        for tid, lang in self.language.items():
            key = lang or "?"
            by_lang[key] = by_lang.get(key, 0) + 1
            if self.keyword_count.get(tid):
                kw_by_lang[key] = kw_by_lang.get(key, 0) + 1
        ids_hash = hashlib.sha256(",".join(map(str, sorted(self.title))).encode()).hexdigest()[:12]
        return {
            "series": len(self.title),
            "ids_sha256": ids_hash,
            "languages": dict(sorted(by_lang.items(), key=lambda kv: -kv[1])),
            "coverage": {
                "embedding": round(len(self.has_embedding) / n, 3),
                "keywords": round(sum(1 for c in self.keyword_count.values() if c) / n, 3),
                "genres": round(sum(1 for g in self.genres.values() if g) / n, 3),
                "overview": round(len(self.has_overview) / n, 3),
                "number_of_seasons": round(len(self.has_seasons) / n, 3),
            },
            "keyword_coverage_by_language": {
                lang: round(kw_by_lang.get(lang, 0) / count, 3) for lang, count in by_lang.items()
            },
        }


def load_catalog() -> Catalog:
    cat = Catalog()
    rows = db.fetch_all(
        """
        SELECT tmdb_id, title_en, original_language, popularity,
               embedding IS NOT NULL, COALESCE(overview, '') <> '', COALESCE(number_of_seasons, 0) > 0
        FROM series
        """
    )
    for tid, title, lang, pop, has_emb, has_ov, has_seasons in rows:
        cat.title[tid] = title or str(tid)
        cat.language[tid] = lang
        cat.popularity[tid] = pop
        cat.genres[tid] = set()
        cat.keyword_count[tid] = 0
        if has_emb:
            cat.has_embedding.add(tid)
        if has_ov:
            cat.has_overview.add(tid)
        if has_seasons:
            cat.has_seasons.add(tid)
    for tid, gid in db.fetch_all("SELECT tmdb_id, genre_id FROM series_genres"):
        cat.genres.setdefault(tid, set()).add(gid)
    for tid, count in db.fetch_all("SELECT tmdb_id, COUNT(*) FROM series_keywords GROUP BY tmdb_id"):
        cat.keyword_count[tid] = count
    return cat


# =====================================
# Running
# =====================================


def rank_profile(ratings: list[tuple[int, int, bool]], catalog_size: int) -> tuple[list[int], list[float]]:
    """Full ranking from the engine, with a cold cache so runs don't depend on each other."""
    features.clear_cache()
    recs = service.get_recommendations(user_ratings=ratings, top_n=catalog_size)
    return [r["tmdb_id"] for r in recs], [r["score"] for r in recs]


def feature_breakdown(top: list[int], likes: tuple[int, ...]) -> dict[str, dict[str, float]]:
    """Mean raw similarity and weighted contribution of each feature, over (top-k item, like) pairs."""
    out = {}
    for name, func in FEATURE_FUNCS.items():
        values = [func(item, like) for item in top for like in likes]
        raw = m.mean(values)
        weight = constants.FEATURE_WEIGHTS.get(name, 0.0)
        out[name] = {
            "weight": weight,
            "mean_similarity": round(raw, 4),
            "contribution": round(raw * weight, 4),
        }
    return out


def evaluate_profile(
    profile: Profile,
    catalog: Catalog,
    k: int = DEFAULT_K,
    leave_one_out: bool = True,
    pop_pct: Mapping[int, float] | None = None,
) -> dict[str, Any]:
    pop_pct = pop_pct if pop_pct is not None else m.popularity_percentiles(catalog.popularity)
    n = len(catalog.title)

    started = time.perf_counter()
    ranked, scores = rank_profile(profile.ratings(), n)
    latency_ms = (time.perf_counter() - started) * 1000
    top = ranked[:k]

    liked_genres = [catalog.genres.get(i, set()) for i in profile.likes]
    target_genres = m.dominant_genres(liked_genres)
    language = m.majority([catalog.language.get(i) for i in profile.likes])
    rated = set(profile.likes) | set(profile.dislikes)

    result: dict[str, Any] = {
        "id": profile.id,
        "description": profile.description,
        "metrics": {
            "recall@k": m.recall_at_k(ranked, profile.relevant, k),
            "recall@50": m.recall_at_k(ranked, profile.relevant, DEEP_K),
            "ndcg@k": m.ndcg_at_k(ranked, profile.relevant, k),
            "mrr": m.reciprocal_rank(ranked, profile.relevant),
            "hit@k": m.hit_at_k(ranked, profile.relevant, k),
            "avoid@k": m.avoid_rate_at_k(ranked, profile.avoid, k),
            "genre_match@k": m.genre_match_at_k(ranked, catalog.genres, target_genres, k),
            "language_match@k": m.language_match_at_k(ranked, catalog.language, language, k),
            "diversity@k": m.intra_list_diversity(ranked, catalog.genres, k),
            "popularity_pct@k": m.mean([pop_pct.get(i, 0.0) for i in top]),
            "excluded_by_dislikes": len(catalog.ids - rated) - len(ranked),
            "latency_ms": latency_ms,
        },
        "profile_language": language,
        "dominant_genres": sorted(target_genres),
        "scores": {
            "top1": scores[0] if scores else None,
            "at_k": scores[k - 1] if len(scores) >= k else None,
            "spread_top_k": (scores[0] - scores[min(k, len(scores)) - 1]) if scores else None,
            "stdev_top50": statistics.pstdev(scores[:DEEP_K]) if len(scores) > 1 else None,
        },
        "relevant_ranks": {str(i): m.rank_of(ranked, i) for i in profile.relevant},
        "avoid_ranks": {str(i): m.rank_of(ranked, i) for i in profile.avoid},
        "top": [
            {
                "rank": rank,
                "tmdb_id": tid,
                "title": catalog.title.get(tid, str(tid)),
                "language": catalog.language.get(tid),
                "score": scores[rank - 1],
                "label": "relevant" if tid in profile.relevant else "avoid" if tid in profile.avoid else "",
            }
            for rank, tid in enumerate(top, start=1)
        ],
        "features": feature_breakdown(top, profile.likes),
    }

    if leave_one_out:
        loo_ranks = {}
        for held_out in profile.likes:
            loo_ranked, _ = rank_profile(profile.ratings(drop=held_out), n)
            loo_ranks[str(held_out)] = m.rank_of(loo_ranked, held_out)
        ranks = list(loo_ranks.values())
        result["loo_ranks"] = loo_ranks
        result["metrics"]["loo_hit@k"] = m.mean([1.0 if r and r <= k else 0.0 for r in ranks])
        result["metrics"]["loo_hit@50"] = m.mean([1.0 if r and r <= DEEP_K else 0.0 for r in ranks])
        result["metrics"]["loo_mrr"] = m.mean([1.0 / r if r else 0.0 for r in ranks])

    return result


def aggregate(profile_results: list[dict[str, Any]], catalog: Catalog, k: int) -> dict[str, Any]:
    names = sorted({name for r in profile_results for name in r["metrics"]})
    means = {
        name: m.mean([r["metrics"][name] for r in profile_results if name in r["metrics"]]) for name in names
    }
    shown = {item["tmdb_id"] for r in profile_results for item in r["top"]}
    feature_names = list(FEATURE_FUNCS)
    contribution = {
        f: m.mean([r["features"][f]["contribution"] for r in profile_results]) for f in feature_names
    }
    return {
        "mean": means,
        "catalog_coverage@k": len(shown) / len(catalog.title) if catalog.title else 0.0,
        "distinct_items_shown": len(shown),
        "mean_feature_contribution": contribution,
    }


def config_snapshot(k: int) -> dict[str, Any]:
    return {
        "k": k,
        "deep_k": DEEP_K,
        "feature_weights": dict(constants.FEATURE_WEIGHTS),
        "dislike_exclusion_threshold": constants.DISLIKE_EXCLUSION_THRESHOLD,
        "top_keywords_count": constants.TOP_KEYWORDS_COUNT,
        "decade_diff_max": constants.DECADE_DIFF_MAX,
        "seasons_diff_max": constants.SEASONS_DIFF_MAX,
        "min_likes": constants.MIN_LIKES,
        "min_total_ratings": constants.MIN_TOTAL_RATINGS,
        "anchors_used": False,
        "filters_used": False,
    }


def git_info() -> dict[str, Any]:
    def run(*args: str) -> str:
        try:
            out = subprocess.run(["git", *args], cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=10)
            return out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    return {
        "commit": run("rev-parse", "--short", "HEAD") or None,
        "branch": run("rev-parse", "--abbrev-ref", "HEAD") or None,
        "dirty": bool(run("status", "--porcelain", "--untracked-files=no")),
    }


def run_evaluation(
    label: str,
    k: int = DEFAULT_K,
    leave_one_out: bool = True,
    only: list[str] | None = None,
    profiles_path: Path = PROFILES_PATH,
) -> dict[str, Any]:
    version, profiles = load_profiles(profiles_path)
    if only:
        profiles = [p for p in profiles if p.id in only]

    catalog = load_catalog()
    errors = validate_profiles(profiles, catalog.ids)
    if errors:
        raise ValueError("Invalid evaluation profiles:\n  " + "\n  ".join(errors))

    pop_pct = m.popularity_percentiles(catalog.popularity)
    started = time.perf_counter()
    results = []
    for p in profiles:
        logger.info("Evaluating profile %s", p.id)
        results.append(evaluate_profile(p, catalog, k=k, leave_one_out=leave_one_out, pop_pct=pop_pct))

    return {
        "schema_version": SCHEMA_VERSION,
        "label": label,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "duration_s": round(time.perf_counter() - started, 1),
        "git": git_info(),
        "profiles_version": version,
        "config": config_snapshot(k),
        "catalog": catalog.fingerprint(),
        "aggregate": aggregate(results, catalog, k),
        "profiles": results,
    }


# =====================================
# Output
# =====================================


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.0f}" if abs(value) >= 100 else f"{value:.3f}"
    return str(value)


SUMMARY_COLUMNS = [
    "recall@k",
    "ndcg@k",
    "mrr",
    "avoid@k",
    "loo_hit@k",
    "loo_hit@50",
    "genre_match@k",
    "language_match@k",
    "diversity@k",
    "popularity_pct@k",
    "excluded_by_dislikes",
    "latency_ms",
]


def render_markdown(result: dict[str, Any]) -> str:
    k = result["config"]["k"]
    cols = [c for c in SUMMARY_COLUMNS if any(c in p["metrics"] for p in result["profiles"])]
    lines = [
        f"# Evaluation: {result['label']}",
        "",
        f"- created: {result['created_at']} ({result['duration_s']}s)",
        f"- git: {result['git']['commit']} on {result['git']['branch']}"
        + (" (uncommitted changes)" if result["git"]["dirty"] else ""),
        f"- profiles version: {result['profiles_version']}, k = {k} (metrics ending in @k use k)",
        f"- catalog: {result['catalog']['series']} series, ids {result['catalog']['ids_sha256']}, "
        f"languages {result['catalog']['languages']}",
        f"- coverage: {result['catalog']['coverage']}",
        f"- keyword coverage by language: {result['catalog']['keyword_coverage_by_language']}",
        "",
        "## Summary",
        "",
        "| profile | " + " | ".join(cols) + " |",
        "|---|" + "---|" * len(cols),
    ]
    for p in result["profiles"]:
        lines.append(f"| {p['id']} | " + " | ".join(_fmt(p["metrics"].get(c)) for c in cols) + " |")
    agg = result["aggregate"]
    lines.append("| **mean** | " + " | ".join(f"**{_fmt(agg['mean'].get(c))}**" for c in cols) + " |")
    lines += [
        "",
        f"Catalog coverage@{k}: {agg['catalog_coverage@k']:.3f} "
        f"({agg['distinct_items_shown']} distinct series shown across all profiles)",
        "",
        "## Mean weighted contribution per feature (top-k vs likes)",
        "",
        "| feature | weight | mean contribution |",
        "|---|---|---|",
    ]
    for f, contrib in agg["mean_feature_contribution"].items():
        lines.append(f"| {f} | {result['config']['feature_weights'].get(f, 0)} | {contrib:.4f} |")

    for p in result["profiles"]:
        lines += [
            "",
            f"## {p['id']}: {p['description']}",
            "",
            f"language {p['profile_language']}, dominant genres {p['dominant_genres']}, "
            f"scores top1 {_fmt(p['scores']['top1'])} / @k {_fmt(p['scores']['at_k'])}, "
            f"stdev top-50 {_fmt(p['scores']['stdev_top50'])}",
            "",
            f"relevant ranks: {p['relevant_ranks']}",
            "",
            f"avoid ranks: {p['avoid_ranks']}",
            "",
        ]
        if "loo_ranks" in p:
            lines += [f"leave-one-out ranks: {p['loo_ranks']}", ""]
        lines += ["| # | title | lang | score | label |", "|---|---|---|---|---|"]
        for item in p["top"]:
            lines.append(
                f"| {item['rank']} | {item['title']} | {item['language']} | {item['score']:.3f} | "
                f"{item['label']} |"
            )
    return "\n".join(lines) + "\n"


def write_results(result: dict[str, Any], out_dir: Path = RESULTS_DIR) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = result["created_at"][:10]
    safe_label = "".join(c if c.isalnum() or c in "-_" else "-" for c in result["label"])
    base = out_dir / f"{stamp}-{safe_label}"
    json_path = base.with_suffix(".json")
    md_path = base.with_suffix(".md")
    json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(render_markdown(result), encoding="utf-8")
    return json_path, md_path


def compare(old: dict[str, Any], new: dict[str, Any]) -> str:
    """Side-by-side metric deltas between two result files."""
    lines = [
        f"Comparing '{old['label']}' ({old['git']['commit']}) -> '{new['label']}' ({new['git']['commit']})"
    ]
    if old["catalog"]["ids_sha256"] != new["catalog"]["ids_sha256"]:
        lines.append("WARNING: catalogs differ - deltas mix data changes with algorithm changes")
    if old["profiles_version"] != new["profiles_version"]:
        lines.append("WARNING: profile versions differ - results are not directly comparable")
    if old["config"]["k"] != new["config"]["k"]:
        lines.append("WARNING: different k")

    def row(name: str, a: float | None, b: float | None) -> str:
        if a is None or b is None:
            return f"  {name:<22} {_fmt(a):>8} -> {_fmt(b):>8}"
        delta = b - a
        direction = METRIC_DIRECTION.get(name, 0)
        mark = ""
        if direction and abs(delta) > 1e-9:
            mark = "  better" if delta * direction > 0 else "  WORSE"
        return f"  {name:<22} {_fmt(a):>8} -> {_fmt(b):>8}  ({delta:+.3f}){mark}"

    lines.append("\nMean over profiles:")
    for name in sorted(set(old["aggregate"]["mean"]) | set(new["aggregate"]["mean"])):
        lines.append(row(name, old["aggregate"]["mean"].get(name), new["aggregate"]["mean"].get(name)))
    lines.append(
        row(
            "catalog_coverage@k",
            old["aggregate"]["catalog_coverage@k"],
            new["aggregate"]["catalog_coverage@k"],
        )
    )

    old_profiles = {p["id"]: p for p in old["profiles"]}
    key_metrics = ["recall@k", "ndcg@k", "avoid@k", "loo_hit@k", "language_match@k"]
    for p in new["profiles"]:
        before = old_profiles.get(p["id"])
        if before is None:
            lines.append(f"\n{p['id']}: new profile")
            continue
        lines.append(f"\n{p['id']}:")
        for name in key_metrics:
            lines.append(row(name, before["metrics"].get(name), p["metrics"].get(name)))
    return "\n".join(lines)
