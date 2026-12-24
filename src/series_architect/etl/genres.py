"""
Genre enrichment: IMDb main genres and sub-genres for every series.

Steps (all idempotent):
  1. Make sure ``series.imdb_id`` and the ``series_tags`` table exist.
  2. Look up missing IMDb ids through TMDB's /tv/{id}/external_ids.
  3. Read IMDb genres from IMDb's non-commercial ``title.basics.tsv.gz``
     (https://datasets.imdbws.com, personal and non-commercial use).
  4. Build main genres and keyword sub-genres (recommender/taxonomy.py).
  5. For series without keyword sub-genres, assign the closest sub-genre by
     embedding similarity between the overview and each sub-genre's
     description, but only when that is accurate enough: accuracy is first
     measured on series that do have keyword sub-genres.
  6. Replace ``series_tags`` in one transaction and print a markdown report.

Run:  python -m series_architect.etl.genres --imdb-basics title.basics.tsv.gz
The embedding step needs the optional dependency group ``.[embeddings]``.
"""

from __future__ import annotations

import argparse
import gzip
import logging
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import requests
from psycopg2.extras import execute_values

from series_architect import db
from series_architect.etl.embeddings import MODEL_NAME
from series_architect.etl.tmdb import tmdb_get
from series_architect.recommender.taxonomy import (
    ALL_SUBGENRE_KEYWORDS,
    SUBGENRES,
    allowed_subgenres,
    main_genres,
    subgenres_from_keywords,
)

logger = logging.getLogger(__name__)

SCHEMA = [
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS imdb_id text",
    """
    CREATE TABLE IF NOT EXISTS series_tags (
        tmdb_id integer NOT NULL,
        tag text NOT NULL,
        kind text NOT NULL CHECK (kind IN ('genre', 'subgenre')),
        source text NOT NULL,
        score real,
        PRIMARY KEY (tmdb_id, tag)
    )
    """,
    "CREATE INDEX IF NOT EXISTS series_tags_tag_idx ON series_tags (kind, tag)",
]

# The embedding sub-genre is kept only if it was right at least this often on
# the series whose sub-genres we know from keywords.
MIN_EMBEDDING_PRECISION = 0.5
THRESHOLDS = (0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50)


def ensure_schema() -> None:
    for statement in SCHEMA:
        db.execute(statement)


def _external_imdb_id(tmdb_id: int) -> tuple[int, str | None]:
    try:
        return tmdb_id, tmdb_get(f"/tv/{tmdb_id}/external_ids").get("imdb_id") or None
    except requests.RequestException:
        logger.warning("external_ids failed for %s", tmdb_id)
        return tmdb_id, None


def fill_imdb_ids() -> int:
    missing = [r[0] for r in db.fetch_all("SELECT tmdb_id FROM series WHERE imdb_id IS NULL")]
    logger.info("Looking up IMDb ids for %d series", len(missing))
    with ThreadPoolExecutor(max_workers=8) as pool:
        found = [(imdb, tid) for tid, imdb in pool.map(_external_imdb_id, missing) if imdb]
    if found:
        with db.connection() as conn, conn.cursor() as cur:
            execute_values(
                cur,
                "UPDATE series s SET imdb_id = v.imdb FROM (VALUES %s) AS v(imdb, tmdb_id) "
                "WHERE s.tmdb_id = v.tmdb_id",
                found,
            )
    return len(found)


def read_imdb_genres(path: str, imdb_ids: set[str]) -> dict[str, list[str]]:
    genres: dict[str, list[str]] = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        next(f)  # header
        for line in f:
            tconst, _, rest = line.partition("\t")
            if tconst not in imdb_ids:
                continue
            value = rest.rstrip("\n").rsplit("\t", 1)[-1]
            if value and value != "\\N":
                genres[tconst] = value.split(",")
    return genres


def load_catalog() -> dict[int, dict]:
    series = {
        tid: {"imdb_id": imdb, "language": lang, "tmdb_genres": set(), "keywords": [], "embedding": None}
        for tid, imdb, lang in db.fetch_all("SELECT tmdb_id, imdb_id, original_language FROM series")
    }
    for tid, gid in db.fetch_all("SELECT tmdb_id, genre_id FROM series_genres"):
        if tid in series:
            series[tid]["tmdb_genres"].add(gid)
    rows = db.fetch_all(
        "SELECT sk.tmdb_id, lower(k.name) FROM series_keywords sk "
        "JOIN keywords k ON k.keyword_id = sk.keyword_id WHERE lower(k.name) = ANY(%s)",
        (list(ALL_SUBGENRE_KEYWORDS),),
    )
    for tid, name in rows:
        if tid in series:
            series[tid]["keywords"].append(name)
    for tid, emb in db.fetch_all("SELECT tmdb_id, embedding::text FROM series WHERE embedding IS NOT NULL"):
        if tid in series:
            v = np.array([float(x) for x in emb.strip("[]").split(",")], dtype=np.float32)
            series[tid]["embedding"] = v / (np.linalg.norm(v) or 1.0)
    return series


def _best_subgenre(emb, allowed, desc_vectors):
    if emb is None or not allowed:
        return None, 0.0
    scores = [(float(desc_vectors[s.slug] @ emb), s.slug) for s in allowed]
    score, slug = max(scores)
    return slug, score


def embedding_subgenres(
    series: dict[int, dict],
) -> tuple[dict[int, tuple[str, float]], list[tuple], float | None]:
    """Measure, then (if accurate enough) assign one embedding sub-genre per unlabeled series."""
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        logger.warning("sentence-transformers not installed; skipping embedding sub-genres")
        return {}, [], None

    model = SentenceTransformer(MODEL_NAME)
    vecs = model.encode([s.description for s in SUBGENRES], normalize_embeddings=True)
    desc_vectors = {s.slug: v for s, v in zip(SUBGENRES, vecs, strict=True)}

    labeled, unlabeled = [], []
    for tid, s in series.items():
        allowed = allowed_subgenres(s["base_genres"])
        slug, score = _best_subgenre(s["embedding"], allowed, desc_vectors)
        if slug is None:
            continue
        if s["kw_subgenres"]:
            random_hit = len(s["kw_subgenres"] & {a.slug for a in allowed}) / len(allowed)
            labeled.append((slug in s["kw_subgenres"], score, random_hit))
        else:
            unlabeled.append((tid, slug, score))

    accuracy = []
    chosen = None
    for thr in THRESHOLDS:
        kept = [hit for hit, score, _ in labeled if score >= thr]
        precision = sum(kept) / len(kept) if kept else 0.0
        coverage = sum(score >= thr for _, _, score in unlabeled) / len(unlabeled) if unlabeled else 0.0
        accuracy.append((thr, len(kept), round(precision, 3), round(coverage, 3)))
        if chosen is None and kept and precision >= MIN_EMBEDDING_PRECISION and len(kept) >= 30:
            chosen = thr
    baseline = sum(r for _, _, r in labeled) / len(labeled) if labeled else 0.0
    accuracy.append(("random pick", len(labeled), round(baseline, 3), None))
    if chosen is None:
        logger.info("Embedding sub-genres not accurate enough; none assigned")
        return {}, accuracy, None
    return {tid: (slug, score) for tid, slug, score in unlabeled if score >= chosen}, accuracy, chosen


def build_tags(series: dict[int, dict], imdb: dict[str, list[str]], use_embedding: bool):
    for s in series.values():
        s["imdb_genres"] = imdb.get(s["imdb_id"] or "", [])
        s["kw_subgenres"] = subgenres_from_keywords(s["keywords"])
        # Genres before sub-genres add their parents: used to limit the embedding.
        s["base_genres"] = main_genres(s["tmdb_genres"], s["imdb_genres"], ())

    emb_subs, accuracy, threshold = embedding_subgenres(series) if use_embedding else ({}, [], None)

    rows = []
    for tid, s in series.items():
        subs = {slug: ("keywords", None) for slug in s["kw_subgenres"]}
        if not subs and tid in emb_subs:
            slug, score = emb_subs[tid]
            subs[slug] = ("embedding", round(score, 3))
        genres = main_genres(s["tmdb_genres"], s["imdb_genres"], subs.keys())
        s["genres"], s["subgenres"] = genres, subs
        for g in sorted(genres):
            source = "imdb" if g in s["imdb_genres"] else "tmdb"
            if source == "tmdb" and g not in s["base_genres"]:
                source = "derived"
            rows.append((tid, g, "genre", source, None))
        for slug, (source, score) in subs.items():
            rows.append((tid, slug, "subgenre", source, score))
    return rows, accuracy, threshold


def write_tags(rows: list[tuple]) -> None:
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM series_tags")
        execute_values(cur, "INSERT INTO series_tags (tmdb_id, tag, kind, source, score) VALUES %s", rows)


def report(series, imdb_found, rows, accuracy, threshold) -> str:
    total = len(series)
    by_lang = Counter(s["language"] for s in series.values())
    out = ["## Genre enrichment\n"]
    lines = [
        "| Language | Series | IMDb id | IMDb genres | Keyword sub-genre | Any sub-genre | Avg main genres |"
    ]
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for lang, n in by_lang.most_common() + [("all", total)]:
        group = [s for s in series.values() if lang == "all" or s["language"] == lang]
        lines.append(
            f"| {lang} | {n} | {sum(bool(s['imdb_id']) for s in group)} | "
            f"{sum(bool(s['imdb_genres']) for s in group)} | {sum(bool(s['kw_subgenres']) for s in group)} | "
            f"{sum(bool(s['subgenres']) for s in group)} | "
            f"{sum(len(s['genres']) for s in group) / len(group):.2f} |"
        )
    out.append("\n".join(lines) + "\n")
    out.append(f"IMDb ids added this run: {imdb_found}\n")

    if accuracy:
        acc = [
            "| Threshold | Labeled series kept | Precision | Unlabeled coverage |",
            "| --- | --- | --- | --- |",
        ]
        acc += [f"| {t} | {n} | {p} | {c if c is not None else ''} |" for t, n, p, c in accuracy]
        out.append(
            "### Embedding sub-genre accuracy (checked against keyword sub-genres)\n\n"
            + "\n".join(acc)
            + f"\n\nChosen threshold: {threshold if threshold is not None else 'none (too inaccurate)'}\n"
        )

    tag_counts = Counter((kind, tag, source) for _, tag, kind, source, _ in rows)
    main = Counter()
    for (kind, tag, _), c in tag_counts.items():
        if kind == "genre":
            main[tag] += c
    out.append(
        "### Main genres\n\n| Genre | Series |\n| --- | --- |\n"
        + "\n".join(f"| {g} | {c} |" for g, c in main.most_common())
        + "\n"
    )
    sub_lines = ["| Sub-genre | From keywords | From embedding |", "| --- | --- | --- |"]
    for sg in SUBGENRES:
        sub_lines.append(
            f"| {sg.name} | {tag_counts[('subgenre', sg.slug, 'keywords')]} | "
            f"{tag_counts[('subgenre', sg.slug, 'embedding')]} |"
        )
    out.append("### Sub-genres\n\n" + "\n".join(sub_lines) + "\n")

    rng = random.Random(1)
    pool = [t for t, s in series.items() if s["subgenres"]]
    sample = rng.sample(pool, k=min(25, len(pool)))
    titles = dict(db.fetch_all("SELECT tmdb_id, title_en FROM series WHERE tmdb_id = ANY(%s)", (sample,)))
    ex = ["| Series | Language | Main genres | Sub-genres |", "| --- | --- | --- | --- |"]
    for t in sample:
        s = series[t]
        subs = ", ".join(f"{k} ({v[0][0]})" for k, v in s["subgenres"].items())
        ex.append(f"| {titles.get(t)} | {s['language']} | {', '.join(sorted(s['genres']))} | {subs} |")
    out.append("### Random examples (k = keywords, e = embedding)\n\n" + "\n".join(ex) + "\n")
    return "\n".join(out)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--imdb-basics", help="path to IMDb title.basics.tsv.gz")
    parser.add_argument("--no-embedding", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="report only, do not write series_tags")
    args = parser.parse_args()

    ensure_schema()
    imdb_found = fill_imdb_ids()
    series = load_catalog()
    ids = {s["imdb_id"] for s in series.values() if s["imdb_id"]}
    imdb = read_imdb_genres(args.imdb_basics, ids) if args.imdb_basics else {}
    logger.info("IMDb genres for %d of %d series with an IMDb id", len(imdb), len(ids))

    rows, accuracy, threshold = build_tags(series, imdb, use_embedding=not args.no_embedding)
    if not args.dry_run:
        write_tags(rows)
        logger.info("Wrote %d tags", len(rows))
    print("=== GENRES REPORT ===")
    print(report(series, imdb_found, rows, accuracy, threshold))
    print("=== END GENRES REPORT ===")


if __name__ == "__main__":
    main()
