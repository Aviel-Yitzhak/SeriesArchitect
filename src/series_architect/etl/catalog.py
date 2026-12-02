"""Catalog maintenance: expand by language, or refresh every existing series."""

import argparse
import logging
import time

from series_architect.db import fetch_all
from series_architect.etl.tmdb import discover_series_ids, fetch_raw_data, save_to_db
from series_architect.logging_config import configure_logging

logger = logging.getLogger(__name__)

API_DELAY_SECONDS = 0.1


def update_catalog_by_language(lang_code="en", pages=1):
    """
    Fetches new series from TMDB based on language.
    Useful for expanding the catalog (e.g., adding Korean or Spanish series).

    :param lang_code: Language code (e.g., 'es', 'he', 'ko').
    :param pages: Number of pages to scan (20 series per page).
    """
    logger.info("Starting catalog update (language=%s, pages=%s)", lang_code, pages)

    # 1. Discovery Phase
    new_ids = discover_series_ids(lang_code=lang_code, pages=pages)
    logger.info("Discovered %d series IDs", len(new_ids))

    count = 0
    for tmdb_id in new_ids:
        # 2. ETL Execution Phase
        # Fetch raw data automatically handles status, country, and TBA logic
        data = fetch_raw_data(tmdb_id)
        if data and _safe_save(data):
            logger.info("Saved: %s", data["title_en"])
            count += 1
        time.sleep(API_DELAY_SECONDS)  # Rate limiting for API

    logger.info("Finished. Added/updated %d series", count)


def run_maintenance_repair():
    """
    Iterates over all existing series in the database and updates them via TMDB.
    Essential for fixing data bugs (e.g., missing countries) and updating series status.
    """
    logger.info("Starting maintenance repair")

    # 1. Fetch all existing IDs from DB
    query = "SELECT tmdb_id FROM series"
    rows = fetch_all(query)

    if not rows:
        logger.info("Database is empty. Nothing to repair.")
        return

    total = len(rows)
    logger.info("Found %d series in database", total)

    for i, row in enumerate(rows):
        tmdb_id = row[0]

        # Log progress every 10 items to avoid clutter
        if i % 10 == 0:
            logger.info("Processing %d/%d", i, total)

        # 2. Re-fetch and Save
        # This forces the ETL to re-process and apply all current logic fixes
        data = fetch_raw_data(tmdb_id)
        if data:
            _safe_save(data)

        time.sleep(API_DELAY_SECONDS)

    logger.info("Maintenance complete")


def _safe_save(data: dict) -> bool:
    """Save one series; log and continue if the database rejects it."""
    try:
        save_to_db(data)
        return True
    except Exception:
        logger.exception("Failed to save series %s", data.get("tmdb_id"))
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Series Architect catalog maintenance")
    sub = parser.add_subparsers(dest="command", required=True)
    expand = sub.add_parser("expand", help="Add popular series in a language")
    expand.add_argument("language", help="ISO 639-1 code, e.g. en, he, ko")
    expand.add_argument("--pages", type=int, default=1, help="20 series per page")
    sub.add_parser("repair", help="Re-fetch every series already in the database")
    args = parser.parse_args()

    configure_logging()
    if args.command == "expand":
        update_catalog_by_language(args.language, pages=args.pages)
    else:
        run_maintenance_repair()


if __name__ == "__main__":
    main()
