"""
Quality and binge-ability signals for every series.

* **IMDb rating** from IMDb's non-commercial ``title.ratings.tsv.gz``
  (average rating and number of votes).
* **Awards** from Wikidata (CC0): statements "award received" (P166) and
  "nominated for" (P1411) on the series' Wikidata item, found by IMDb id
  (P345). This covers the Emmys, Golden Globes, BAFTAs, the Israeli Academy
  of Film and Television and many more.
* **quality_score** in [0, 1]: half a vote-weighted IMDb rating, half awards.
* **low_binge**: talk shows and news, kids' shows, reality and game shows.
  They stay in the catalog but are ranked lower (recommender/quality.py).

Run after etl/genres.py (low_binge reads series_tags):
    python -m series_architect.etl.quality --imdb-ratings title.ratings.tsv.gz
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import math
import re
import time
from collections import Counter

import requests
from psycopg2.extras import execute_values

from series_architect import db

logger = logging.getLogger(__name__)

SCHEMA = [
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS imdb_rating real",
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS imdb_votes integer",
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS award_wins integer",
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS award_nominations integer",
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS quality_score real",
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS low_binge boolean",
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS major_awards jsonb",
    "ALTER TABLE series ADD COLUMN IF NOT EXISTS excluded boolean NOT NULL DEFAULT false",
]

# Award-ceremony broadcasts (Golden Globe Awards, AVN Awards...) are not
# series anyone binges. They stay in the database but are hidden from the
# rating page and the picks (excluded = true). Reversible: set it to false.
AWARD_SHOW_KEYWORDS = {"award show", "awards show", "award ceremony", "awards ceremony"}
AWARD_SHOW_TITLE = re.compile(r"\b(awards?|oscars|emmys|grammys|golden globes?)\b", re.IGNORECASE)
SCRIPTED_GENRES = {
    18,
    35,
    80,
    10765,
    10759,
    9648,
    16,
}  # drama, comedy, crime, sci-fi, action, mystery, animation

# Prestigious TV awards shown with a trophy on the picks screen. Matched on the
# English label of the Wikidata award item (categories included, e.g.
# "Primetime Emmy Award for Outstanding Drama Series"). Order = display order.
MAJOR_AWARDS = (
    ("Emmy", ("Primetime Emmy Award",)),
    ("Golden Globe", ("Golden Globe Award",)),
    (
        "BAFTA",
        ("British Academy Television Award", "BAFTA TV Award", "British Academy Television Craft Award"),
    ),
    ("International Emmy", ("International Emmy Award",)),
    ("Peabody", ("Peabody Award",)),
    ("Israeli TV Academy", ("Israeli Television Academy Award", "Israeli Academy of Film and Television")),
)

WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
USER_AGENT = "SeriesArchitect/0.2 (https://github.com/Aviel-Yitzhak/SeriesArchitect; portfolio project)"
WIKIDATA_BATCH = 150

# Vote-weighted ("Bayesian") rating: a show with few votes is pulled towards
# the catalog mean, so 9.4 from 300 votes does not beat 9.2 from 2 million.
PRIOR_VOTES = 5000
RATING_FLOOR, RATING_CEIL = 6.5, 9.0
# Awards: wins count fully, nominations a quarter; log scale, 10 wins = 1.0
NOMINATION_WEIGHT = 0.25
AWARDS_SATURATION = 10

# Main genres (series_tags) and sub-genres that make a show "low binge".
LOW_BINGE_GENRES = {"Talk-Show", "News", "Reality-TV", "Game-Show"}
LOW_BINGE_SUBGENRES = {"kids-cartoon", "late-night", "reality-competition"}
TMDB_KIDS = 10762


def ensure_schema() -> None:
    for statement in SCHEMA:
        db.execute(statement)


def read_imdb_ratings(path: str, imdb_ids: set[str]) -> dict[str, tuple[float, int]]:
    ratings = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        next(f)
        for line in f:
            tconst, rating, votes = line.rstrip("\n").split("\t")
            if tconst in imdb_ids:
                ratings[tconst] = (float(rating), int(votes))
    return ratings


def _sparql(query: str) -> list[dict]:
    for attempt in range(4):
        r = requests.post(
            WIKIDATA_SPARQL,
            data={"query": query, "format": "json"},
            headers={"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"},
            timeout=90,
        )
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()["results"]["bindings"]
    r.raise_for_status()
    return []


def wikidata_awards(imdb_ids: list[str]) -> dict[str, tuple[int, int]]:
    """IMDb id -> (award statements, nomination statements)."""
    counts: dict[str, list[int]] = {}
    for i in range(0, len(imdb_ids), WIKIDATA_BATCH):
        batch = " ".join(f'"{x}"' for x in imdb_ids[i : i + WIKIDATA_BATCH])
        for prop, slot in (("P166", 0), ("P1411", 1)):
            rows = _sparql(
                f"""
                SELECT ?imdb (COUNT(DISTINCT ?st) AS ?n) WHERE {{
                  VALUES ?imdb {{ {batch} }}
                  ?item wdt:P345 ?imdb ; p:{prop} ?st .
                }} GROUP BY ?imdb
                """
            )
            for row in rows:
                counts.setdefault(row["imdb"]["value"], [0, 0])[slot] = int(row["n"]["value"])
        time.sleep(1)
    return {k: (v[0], v[1]) for k, v in counts.items()}


def award_family(label: str) -> str | None:
    for family, prefixes in MAJOR_AWARDS:
        if any(label.startswith(p) for p in prefixes):
            return family
    return None


def wikidata_major_awards(imdb_ids: list[str]) -> dict[str, dict[str, int]]:
    """IMDb id -> {award family: number of wins}, prestigious awards only."""
    out: dict[str, dict[str, int]] = {}
    for i in range(0, len(imdb_ids), WIKIDATA_BATCH):
        batch = " ".join(f'"{x}"' for x in imdb_ids[i : i + WIKIDATA_BATCH])
        rows = _sparql(
            f"""
            SELECT ?imdb ?st ?label WHERE {{
              VALUES ?imdb {{ {batch} }}
              ?item wdt:P345 ?imdb ; p:P166 ?st .
              ?st ps:P166 ?award .
              ?award rdfs:label ?label . FILTER(LANG(?label) = "en")
            }}
            """
        )
        seen = set()
        for row in rows:
            st = row["st"]["value"]
            family = award_family(row["label"]["value"])
            if family and st not in seen:
                seen.add(st)
                counts = out.setdefault(row["imdb"]["value"], {})
                counts[family] = counts.get(family, 0) + 1
        time.sleep(1)
    order = [f for f, _ in MAJOR_AWARDS]
    return {k: dict(sorted(v.items(), key=lambda kv: order.index(kv[0]))) for k, v in out.items()}


def bayesian_rating(rating: float | None, votes: int | None, mean: float) -> float | None:
    if rating is None or not votes:
        return None
    return (votes * rating + PRIOR_VOTES * mean) / (votes + PRIOR_VOTES)


def quality_score(weighted_rating: float | None, wins: int, nominations: int) -> float:
    rating_part = 0.0
    if weighted_rating is not None:
        rating_part = min(1.0, max(0.0, (weighted_rating - RATING_FLOOR) / (RATING_CEIL - RATING_FLOOR)))
    awards = wins + NOMINATION_WEIGHT * nominations
    award_part = min(1.0, math.log1p(awards) / math.log1p(AWARDS_SATURATION))
    return round(0.5 * rating_part + 0.5 * award_part, 4)


ROW_FIELDS = ("tmdb_id", "rating", "votes", "wins", "noms", "q", "low", "majors", "excluded", "title", "lang")
DB_FIELDS = 9  # the first nine go to the UPDATE, title and lang are for the report


def build_row(tid, rating, votes, wins, noms, q, low, majors, excluded, title, lang) -> tuple:
    """One series, in ROW_FIELDS order."""
    return (
        tid,
        rating,
        votes,
        wins,
        noms,
        q,
        low,
        json.dumps(majors) if majors else None,
        excluded,
        title,
        lang,
    )


def is_award_show(title: str | None, keyword_names: set[str], tmdb_genres: set[int]) -> bool:
    if keyword_names & AWARD_SHOW_KEYWORDS:
        return True
    return bool(title and AWARD_SHOW_TITLE.search(title) and not tmdb_genres & SCRIPTED_GENRES)


def is_low_binge(genres: set[str], subgenres: set[str], tmdb_genres: set[int]) -> bool:
    return bool(genres & LOW_BINGE_GENRES or subgenres & LOW_BINGE_SUBGENRES or TMDB_KIDS in tmdb_genres)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--imdb-ratings", help="path to IMDb title.ratings.tsv.gz")
    parser.add_argument("--no-wikidata", action="store_true")
    args = parser.parse_args()

    ensure_schema()
    rows = db.fetch_all("SELECT tmdb_id, imdb_id, title_en, original_language FROM series")
    imdb_ids = sorted({r[1] for r in rows if r[1]})

    ratings = read_imdb_ratings(args.imdb_ratings, set(imdb_ids)) if args.imdb_ratings else {}
    awards = {} if args.no_wikidata else wikidata_awards(imdb_ids)
    major = {} if args.no_wikidata else wikidata_major_awards(imdb_ids)
    logger.info("IMDb ratings for %d, Wikidata awards for %d of %d", len(ratings), len(awards), len(imdb_ids))

    tags: dict[int, tuple[set, set]] = {}
    for tid, tag, kind in db.fetch_all("SELECT tmdb_id, tag, kind FROM series_tags"):
        g, s = tags.setdefault(tid, (set(), set()))
        (g if kind == "genre" else s).add(tag)
    tmdb_genres: dict[int, set[int]] = {}
    for tid, gid in db.fetch_all("SELECT tmdb_id, genre_id FROM series_genres"):
        tmdb_genres.setdefault(tid, set()).add(gid)

    keywords: dict[int, set[str]] = {}
    for tid, name in db.fetch_all(
        "SELECT sk.tmdb_id, lower(k.name) FROM series_keywords sk "
        "JOIN keywords k ON k.keyword_id = sk.keyword_id WHERE lower(k.name) = ANY(%s)",
        (list(AWARD_SHOW_KEYWORDS),),
    ):
        keywords.setdefault(tid, set()).add(name)

    rated = [r for r, v in ratings.values() if v >= 1000]
    mean = sum(rated) / len(rated) if rated else 7.5

    out = []
    for tid, imdb, title, lang in rows:
        rating, votes = ratings.get(imdb, (None, None))
        wins, noms = awards.get(imdb, (0, 0))
        q = quality_score(bayesian_rating(rating, votes, mean), wins, noms)
        g, s = tags.get(tid, (set(), set()))
        low = is_low_binge(g, s, tmdb_genres.get(tid, set()))
        majors = major.get(imdb)
        excluded = is_award_show(title, keywords.get(tid, set()), tmdb_genres.get(tid, set()))
        out.append(build_row(tid, rating, votes, wins, noms, q, low, majors, excluded, title, lang))

    with db.connection() as conn, conn.cursor() as cur:
        execute_values(
            cur,
            """
            UPDATE series s SET imdb_rating = v.rating, imdb_votes = v.votes, award_wins = v.wins,
                   award_nominations = v.noms, quality_score = v.q, low_binge = v.low,
                   major_awards = v.majors, excluded = v.excluded
            FROM (VALUES %s) AS v(tmdb_id, rating, votes, wins, noms, q, low, majors, excluded)
            WHERE s.tmdb_id = v.tmdb_id
            """,
            [r[:DB_FIELDS] for r in out],
            template="(%s, %s::real, %s::integer, %s, %s, %s, %s::boolean, %s::jsonb, %s::boolean)",
        )
    logger.info("Updated %d series", len(out))
    print("=== QUALITY REPORT ===")
    print(report(out, mean))
    print("=== END QUALITY REPORT ===")


def report(out, mean) -> str:
    n = len(out)
    lines = [
        "## Quality and binge-ability\n",
        f"Series: {n}. With IMDb rating: {sum(r[1] is not None for r in out)}. "
        f"With 1+ award win: {sum(r[3] > 0 for r in out)}. With 1+ nomination: {sum(r[4] > 0 for r in out)}. "
        f"Low binge: {sum(r[6] for r in out)}. Mean IMDb rating (1000+ votes): {mean:.2f}\n",
    ]
    by_lang = Counter(r[10] for r in out)
    lines.append(
        "| Language | Series | Award winners | Low binge | Avg quality |\n| --- | --- | --- | --- | --- |"
    )
    for lang, c in by_lang.most_common():
        g = [r for r in out if r[10] == lang]
        lines.append(
            f"| {lang} | {c} | {sum(r[3] > 0 for r in g)} | {sum(r[6] for r in g)} | "
            f"{sum(r[5] for r in g) / c:.3f} |"
        )
    top = sorted(out, key=lambda r: -r[5])[:25]
    lines.append("\n### Top 25 by quality\n\n| Series | IMDb | Votes | Wins | Noms | Quality | Low binge |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    lines += [f"| {r[9]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} | {r[6]} |" for r in top]
    low = [r for r in out if r[6]][:30]
    lines.append("\n### Low binge (first 30)\n\n" + ", ".join(str(r[9]) for r in low))
    hidden = [r[9] for r in out if r[8]]
    lines.append(f"\n### Hidden award-show broadcasts ({len(hidden)})\n\n" + ", ".join(map(str, hidden)))
    majors = [r for r in out if r[7]]
    lines.append(f"\n### Prestigious award winners: {len(majors)}\n")
    lines += [f"- {r[9]}: {r[7]}" for r in sorted(majors, key=lambda r: -sum(json.loads(r[7]).values()))[:40]]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
