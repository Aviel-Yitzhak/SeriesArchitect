"""
Vectorized similarity: one series against the whole catalog in a few numpy
operations, instead of ten Python feature functions per pair.

It computes exactly what ``features.calculate_weighted_similarity`` computes
(tests/test_vectorized.py checks this pair by pair), using matrices built
once from the feature caches:

* genres, sub-genres  Jaccard via binary matrices: |A∩B| = G·g, |A∪B| = |A|+|B|-|A∩B|
* keywords            IDF-weighted Jaccard via an inverted index (keyword -> rows)
* co-watch            dense matrix of max(weight a->b, weight b->a)
* embedding           unit vectors, one matrix-vector product
* year, country, popularity, content rating, seasons  elementwise formulas

The matrix is rebuilt when the feature caches change (a new load, or a switch
used by the offline eval), so it never serves stale numbers.
"""

from __future__ import annotations

import logging
from math import log10

import numpy as np

from series_architect.recommender import features
from series_architect.recommender.constants import DECADE_DIFF_MAX, FEATURE_WEIGHTS, SEASONS_DIFF_MAX

logger = logging.getLogger(__name__)

RATING_ORDER = {"TV-Y": 0, "TV-Y7": 1, "TV-G": 2, "TV-PG": 3, "TV-14": 4, "TV-MA": 5, "NR": 3}

_MATRIX: dict = {"key": None, "value": None}


def _state_key():
    """Everything the numbers depend on besides the ids; a change forces a rebuild."""
    return (
        features._cache_loaded_at,
        features.taxonomy_enabled,
        features.subgenres_enabled,
        features.tag_subgenres_enabled,
        features.keyword_mode,
        features.embedding_mode,
        frozenset(features.cowatch_blocked),
    )


class CatalogMatrix:
    def __init__(self, ids: list[int]):
        self.ids = list(ids)
        self.index = {tid: i for i, tid in enumerate(self.ids)}
        n = len(self.ids)
        data = [features.get_series_data(t) or {} for t in self.ids]

        self.genres = self._binary([features.get_series_genres(t) or set() for t in self.ids])
        if features.tag_subgenres_enabled:
            self.subgenres = self._binary([features.get_series_tag_subgenres(t) for t in self.ids])
        else:
            self.subgenres = None

        # Keywords: inverted index and per-series weight sums (IDF mode) or sizes (top10 mode)
        self.idf_mode = features.keyword_mode == "idf"
        if self.idf_mode:
            kw_sets = [features._all_keywords(t) for t in self.ids]
            default = features._KEYWORD_IDF_MAX[0]
            self.kw_weight = lambda k: features._KEYWORD_IDF.get(k, default)
        else:
            kw_sets = [
                features.get_series_keywords(t, top_n=features.TOP_KEYWORDS_COUNT) or set() for t in self.ids
            ]
            self.kw_weight = lambda k: 1.0
        self.kw_sets = kw_sets
        self.kw_rows: dict[int, list[int]] = {}
        for i, ks in enumerate(kw_sets):
            for k in ks:
                self.kw_rows.setdefault(k, []).append(i)
        self.kw_rows_np = {k: np.array(v, dtype=np.int64) for k, v in self.kw_rows.items()}
        self.kw_total = np.array([sum(self.kw_weight(k) for k in ks) for ks in kw_sets], dtype=np.float64)

        # Co-watch: dense, symmetric max of the two directions
        self.cowatch = np.zeros((n, n), dtype=np.float32)
        for t in self.ids:
            if t in features.cowatch_blocked:
                continue
            i = self.index[t]
            for rec, rank in features._RECS.get(t, {}).items():
                j = self.index.get(rec)
                if j is not None:
                    w = 1.0 - (rank - 1) / features.COWATCH_LIST_LENGTH
                    if w > self.cowatch[i, j]:
                        self.cowatch[i, j] = w
                        self.cowatch[j, i] = max(self.cowatch[j, i], w)
        self.cowatch = np.maximum(self.cowatch, self.cowatch.T)

        # Embedding
        dim = next((len(d["embedding"]) for d in data if isinstance(d.get("embedding"), np.ndarray)), 0)
        self.emb = np.zeros((n, dim), dtype=np.float32)
        self.has_emb = np.zeros(n, dtype=bool)
        for i, d in enumerate(data):
            vec = d.get("embedding")
            if not isinstance(vec, np.ndarray) and vec is not None:
                vec = features._unit_vector(vec)
            if isinstance(vec, np.ndarray) and dim:
                self.emb[i] = vec
                self.has_emb[i] = True

        # Scalars (NaN = missing)
        self.year = np.array(
            [d["first_air_date"].year if d.get("first_air_date") else np.nan for d in data], dtype=np.float64
        )
        countries = [tuple(d["origin_country"]) if d.get("origin_country") else None for d in data]
        codes = {c: k for k, c in enumerate(sorted({c for c in countries if c}))}
        self.country = np.array([codes[c] if c else -1 for c in countries], dtype=np.int64)
        pops = [d.get("popularity") or 0 for d in data]
        self.pop_log = np.array([log10(1 + p) if p > 0 else np.nan for p in pops], dtype=np.float64)
        self.rating = np.array(
            [RATING_ORDER.get(d.get("content_rating") or "NR", 3) for d in data], dtype=float
        )
        seasons = [d.get("number_of_seasons") for d in data]
        self.seasons = np.array([s if s else np.nan for s in seasons], dtype=np.float64)
        self.present = np.array([bool(d) for d in data])

    def _binary(self, sets):
        vocab = {v: k for k, v in enumerate(sorted({x for s in sets for x in s}, key=str))}
        m = np.zeros((len(sets), len(vocab)), dtype=np.float32)
        for i, s in enumerate(sets):
            for x in s:
                m[i, vocab[x]] = 1.0
        return m

    @staticmethod
    def _jaccard(m, i):
        inter = m @ m[i]
        size = m.sum(axis=1)
        union = size + size[i] - inter
        out = np.where((size > 0) & (size[i] > 0) & (union > 0), inter / np.maximum(union, 1e-12), 0.0)
        return out

    def similarity_to(self, tmdb_id: int, weights: dict | None = None) -> np.ndarray:
        """Weighted similarity of `tmdb_id` to every series in the matrix."""
        weights = weights or FEATURE_WEIGHTS
        i = self.index[tmdb_id]
        n = len(self.ids)
        total = np.zeros(n, dtype=np.float64)

        def add(name, values):
            w = weights.get(name, 0.0)
            if w:
                total[:] += w * values

        add("genres", self._jaccard(self.genres, i) if self.genres.shape[1] else np.zeros(n))
        if self.subgenres is not None and self.subgenres.shape[1]:
            add("subgenres", self._jaccard(self.subgenres, i))
        add("cowatch", self.cowatch[i].astype(np.float64))

        # Keywords
        shared = np.zeros(n, dtype=np.float64)
        for k in self.kw_sets[i]:
            rows = self.kw_rows_np.get(k)
            if rows is not None:
                shared[rows] += self.kw_weight(k)
        union = self.kw_total + self.kw_total[i] - shared
        kw = np.where((shared > 0) & (union > 0), shared / np.maximum(union, 1e-12), 0.0)
        if not self.kw_sets[i]:
            kw[:] = 0.0
        add("keywords", kw)

        # Embedding
        if features.embedding_mode == "zero" or not self.has_emb[i]:
            emb = np.zeros(n)
        else:
            cos = (self.emb @ self.emb[i]).astype(np.float64)
            emb = (cos + 1) / 2 if features.embedding_mode == "half" else np.maximum(0.0, cos)
            emb = np.where(self.has_emb, emb, 0.0)
        add("embedding", emb)

        with np.errstate(invalid="ignore"):
            year = np.maximum(0.0, 1 - np.abs(self.year - self.year[i]) / DECADE_DIFF_MAX)
            add("year_proximity", np.nan_to_num(year, nan=0.0))
            same = (self.country == self.country[i]) & (self.country >= 0)
            add("origin_country", same.astype(np.float64))
            mx = np.maximum(self.pop_log, self.pop_log[i])
            pop = np.maximum(0.0, 1.0 - np.abs(self.pop_log - self.pop_log[i]) / mx)
            add("popularity", np.nan_to_num(pop, nan=0.0))
            add("content_rating", np.maximum(0.0, 1.0 - np.abs(self.rating - self.rating[i]) / 5.0))
            seas = np.maximum(0.0, 1 - np.abs(self.seasons - self.seasons[i]) / SEASONS_DIFF_MAX)
            add("number_of_seasons", np.nan_to_num(seas, nan=0.0))

        if not self.present[i]:
            return np.zeros(n)
        return np.where(self.present, total, 0.0)


def get_matrix(ids) -> CatalogMatrix:
    """The matrix for at least `ids`. A matrix built for the whole catalog (by
    the warm-up) serves every filtered request; it is rebuilt only when the
    caches changed or an id is missing."""
    key = _state_key()
    current = _MATRIX["value"]
    if _MATRIX["key"] != key or current is None or any(t not in current.index for t in ids):
        wanted = set(ids) | (set(current.ids) if current is not None and _MATRIX["key"] == key else set())
        current = CatalogMatrix(sorted(wanted))
        _MATRIX.update(key=key, value=current)
        logger.info("Similarity matrix built for %d series", len(wanted))
    return current


def aggregate_rows(sims: np.ndarray, method: str) -> np.ndarray:
    """Vectorized aggregate_similarities over the likes (rows) for each candidate (column)."""
    if method == "mean":
        return sims.mean(axis=0)
    if method == "max":
        return sims.max(axis=0)
    if method.startswith("blend"):
        w = int(method[5:]) / 100
        return w * aggregate_rows(sims, "top3") + (1 - w) * sims.mean(axis=0)
    if method.startswith("top"):
        k = max(1, int(method[3:]))
        k = min(k, sims.shape[0])
        return np.sort(sims, axis=0)[-k:].mean(axis=0)
    raise ValueError(f"Unknown score aggregation: {method}")
