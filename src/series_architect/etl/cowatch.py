"""
Co-watch signal: TMDB's "recommendations" for every series.

TMDB builds /tv/{id}/recommendations from what its users watch and rate
together ("viewers also watched"). Content features (genres, keywords,
overview) cannot tell a prestige serialized drama from a network procedural
with a similar premise; co-watching can: Breaking Bad's list holds Better Call
Saul, Ozark and Narcos, not Castle.

Stores up to 40 recommendations per series in ``series_recs`` (only those in
the catalog are used by the engine). Idempotent.

Run: python -m series_architect.etl.cowatch
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

import requests
from psycopg2.extras import execute_values

from series_architect import db
from series_architect.etl.tmdb import tmdb_get

logger = logging.getLogger(__name__)

PAGES = 2  # 20 per page

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS series_recs (
        tmdb_id integer NOT NULL,
        rec_id integer NOT NULL,
        rank smallint NOT NULL,
        PRIMARY KEY (tmdb_id, rec_id)
    )
    """,
]


def ensure_schema() -> None:
    for statement in SCHEMA:
        db.execute(statement)


def fetch_recs(tmdb_id: int) -> tuple[int, list[int] | None]:
    ids: list[int] = []
    try:
        for page in range(1, PAGES + 1):
            data = tmdb_get(f"/tv/{tmdb_id}/recommendations", page=page)
            ids += [r["id"] for r in data.get("results", [])]
            if page >= data.get("total_pages", 1):
                break
    except requests.RequestException:
        logger.warning("recommendations failed for %s", tmdb_id)
        return tmdb_id, None
    seen, ordered = set(), []
    for i in ids:
        if i not in seen and i != tmdb_id:
            seen.add(i)
            ordered.append(i)
    return tmdb_id, ordered


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ensure_schema()
    catalog = {r[0] for r in db.fetch_all("SELECT tmdb_id FROM series")}
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch_recs, sorted(catalog)))
    ok = [(tid, recs) for tid, recs in results if recs is not None]
    rows = [(tid, rec, rank) for tid, recs in ok for rank, rec in enumerate(recs, start=1)]
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM series_recs WHERE tmdb_id = ANY(%s)", ([tid for tid, _ in ok],))
        execute_values(cur, "INSERT INTO series_recs (tmdb_id, rec_id, rank) VALUES %s", rows)
    in_catalog = sum(1 for _, rec, _ in rows if rec in catalog)
    with_any = sum(1 for _, recs in ok if any(r in catalog for r in recs))
    print("=== COWATCH REPORT ===")
    print(
        f"Series: {len(catalog)}. Fetched: {len(ok)}. Recommendations stored: {len(rows)}, "
        f"of which in the catalog: {in_catalog}. Series with at least one in-catalog "
        f"recommendation: {with_any}."
    )
    print("=== END COWATCH REPORT ===")


if __name__ == "__main__":
    main()
