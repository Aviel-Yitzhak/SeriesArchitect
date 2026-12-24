"""
Read-only audit of the catalog: balance, missing fields, and keyword coverage
of the merged TMDB "Sci-Fi & Fantasy" genre.

Run: python -m series_architect.evaluation.catalog_audit
Prints a markdown report between === AUDIT === markers.
"""

from __future__ import annotations

from collections import Counter

from series_architect.db import fetch_all

SCIFI_FANTASY_GENRE_ID = 10765
TOP_KEYWORDS = 120


def _table(headers: list[str], rows: list[tuple]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + " --- |" * len(headers)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def _has_hebrew(text: str | None) -> bool:
    return bool(text) and any("\u0590" <= ch <= "\u05ff" for ch in text)


def audit() -> str:
    out: list[str] = []

    total = fetch_all("SELECT count(*) FROM series")[0][0]
    out.append(f"## Catalog\n\nSeries: {total}\n")

    langs = fetch_all("SELECT original_language, count(*) FROM series GROUP BY 1 ORDER BY 2 DESC")
    out.append("### By original language\n\n" + _table(["Language", "Series"], langs) + "\n")

    missing = fetch_all(
        """
        SELECT
          count(*) FILTER (WHERE embedding IS NULL),
          count(*) FILTER (WHERE poster_path IS NULL OR poster_path = ''),
          count(*) FILTER (WHERE overview IS NULL OR overview = ''),
          count(*) FILTER (WHERE vote_average IS NULL),
          count(*) FILTER (WHERE NOT EXISTS (
              SELECT 1 FROM series_keywords k WHERE k.tmdb_id = s.tmdb_id)),
          count(*) FILTER (WHERE NOT EXISTS (
              SELECT 1 FROM series_genres g WHERE g.tmdb_id = s.tmdb_id))
        FROM series s
        """
    )[0]
    names = ["Embedding", "Poster", "Overview", "vote_average", "Keywords", "Genres"]
    out.append(
        "### Missing fields\n\n"
        + _table(["Field", "Series missing it"], list(zip(names, missing, strict=True)))
        + "\n"
    )

    he_titles = fetch_all("SELECT tmdb_id, title_en, title_he FROM series WHERE title_he IS NOT NULL")
    bad_he = [(t, en, he) for t, en, he in he_titles if not _has_hebrew(he) and he != en]
    out.append(
        f"### `title_he` with no Hebrew letters (and not equal to the English title): {len(bad_he)}\n\n"
        + _table(["tmdb_id", "title_en", "title_he"], bad_he[:30])
        + "\n"
    )

    sf = fetch_all(
        """
        SELECT s.tmdb_id, s.title_en
        FROM series s JOIN series_genres g ON g.tmdb_id = s.tmdb_id
        WHERE g.genre_id = %s ORDER BY s.popularity DESC
        """,
        (SCIFI_FANTASY_GENRE_ID,),
    )
    sf_ids = [r[0] for r in sf]
    kw_rows = fetch_all(
        """
        SELECT sk.tmdb_id, k.keyword_id, k.name
        FROM series_keywords sk JOIN keywords k ON k.keyword_id = sk.keyword_id
        WHERE sk.tmdb_id = ANY(%s)
        """,
        (sf_ids,),
    )
    per_series: dict[int, list[str]] = {}
    counts: Counter = Counter()
    for tid, kid, name in kw_rows:
        per_series.setdefault(tid, []).append(name)
        counts[(kid, name)] += 1
    no_kw = [(t, n) for t, n in sf if t not in per_series]
    out.append(
        f"## Sci-Fi & Fantasy ({len(sf)} series, {len(no_kw)} with no keywords)\n\n"
        + "### Keyword frequency\n\n"
        + _table(
            ["keyword_id", "keyword", "series"], [(k, n, c) for (k, n), c in counts.most_common(TOP_KEYWORDS)]
        )
        + "\n\n### Series and their keywords\n\n"
        + _table(
            ["tmdb_id", "title", "keywords"],
            [(t, n, ", ".join(sorted(per_series.get(t, [])))[:300]) for t, n in sf],
        )
        + "\n"
    )
    glob = fetch_all(
        """
        SELECT k.name, count(*) AS n
        FROM series_keywords sk JOIN keywords k ON k.keyword_id = sk.keyword_id
        GROUP BY k.name HAVING count(*) >= 3 ORDER BY n DESC, k.name
        """
    )
    out.append(
        f"## All keywords used by 3+ series ({len(glob)})\n\n" + "; ".join(f"{n} {c}" for n, c in glob) + "\n"
    )
    genres = fetch_all(
        """
        SELECT g.genre_id, g.genre_name, count(sg.tmdb_id)
        FROM genres g LEFT JOIN series_genres sg ON sg.genre_id = g.genre_id
        GROUP BY 1, 2 ORDER BY 3 DESC
        """
    )
    out.append("## TMDB genres\n\n" + _table(["genre_id", "name", "series"], genres) + "\n")
    nokw = fetch_all(
        """
        SELECT original_language, count(*) FROM series s
        WHERE NOT EXISTS (SELECT 1 FROM series_keywords k WHERE k.tmdb_id = s.tmdb_id)
        GROUP BY 1 ORDER BY 2 DESC
        """
    )
    out.append("## Series with no keywords, by language\n\n" + _table(["Language", "Series"], nokw) + "\n")
    return "\n".join(out)


def main() -> None:
    report = audit()
    print("=== AUDIT ===")
    print(report)
    print("=== END AUDIT ===")


if __name__ == "__main__":
    main()
