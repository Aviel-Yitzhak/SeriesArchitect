"""
Offline script: computes a semantic embedding for every series.
Requires the optional dependency group: pip install -e ".[embeddings]"
"""

import logging

from series_architect.db import execute, fetch_all
from series_architect.logging_config import configure_logging

logger = logging.getLogger(__name__)

MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"


def build_text(title, overview, genres, keywords):
    parts = [title or "", overview or "", genres or "", keywords or ""]
    return ". ".join(p for p in parts if p.strip())


def generate_all_embeddings():
    from sentence_transformers import SentenceTransformer

    logger.info("Loading embedding model %s (first run downloads ~470MB)", MODEL_NAME)
    model = SentenceTransformer(MODEL_NAME)

    query = """
        SELECT s.tmdb_id, s.title_en, s.overview,
               COALESCE(string_agg(DISTINCT g.genre_name, ', '), '') AS genres,
               COALESCE(string_agg(DISTINCT k.name, ', '), '') AS keywords
        FROM series s
        LEFT JOIN series_genres sg ON s.tmdb_id = sg.tmdb_id
        LEFT JOIN genres g ON sg.genre_id = g.genre_id
        LEFT JOIN series_keywords sk ON s.tmdb_id = sk.tmdb_id
        LEFT JOIN keywords k ON sk.keyword_id = k.keyword_id
        GROUP BY s.tmdb_id, s.title_en, s.overview
    """
    rows = fetch_all(query)
    total = len(rows)
    logger.info("Found %d series. Computing embeddings...", total)

    for i, (tmdb_id, title_en, overview, genres, keywords) in enumerate(rows):
        text = build_text(title_en, overview, genres, keywords)

        if not text.strip():
            logger.warning("Skipping %s - no text available", tmdb_id)
            continue

        embedding = model.encode(text).tolist()
        embedding_str = "[" + ",".join(map(str, embedding)) + "]"

        execute(
            "UPDATE series SET embedding = %s::vector WHERE tmdb_id = %s",
            (embedding_str, tmdb_id),
        )

        if i % 50 == 0:
            logger.info("Processed %d/%d", i, total)

    logger.info("All embeddings computed and saved")


if __name__ == "__main__":
    configure_logging()
    generate_all_embeddings()
