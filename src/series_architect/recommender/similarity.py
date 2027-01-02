"""
Series Architect - Similarity Engine

Builds user profiles from ratings and calculates recommendations.
Handles like/dislike logic and exclusion filtering.
"""

import logging
import math

import numpy as np

from series_architect.recommender import quality, vectorized
from series_architect.recommender.constants import (
    DISLIKE_EXCLUSION_THRESHOLD,
    MIN_LIKES,
    MIN_TOTAL_RATINGS,
    RATING_DISLIKE,
    RATING_LIKE,
    RATING_SUPER_LIKE,
    SCORE_AGGREGATION,
    SUBGENRE_CAP,
    SUPER_LIKE_WEIGHT,
    USE_VECTORIZED,
)
from series_architect.recommender.features import (
    calculate_similarities_batch,
    calculate_weighted_similarity,
    get_series_tag_subgenres,
)
from series_architect.recommender.taxonomy import SUBGENRES

logger = logging.getLogger(__name__)


# =====================================
# User Profile Building
# =====================================


def build_user_profile(user_ratings, weights=None):
    """
    Build a user profile from their ratings.

    This creates a "virtual series" that represents the user's taste
    by aggregating the features of their liked series.

    Args:
        user_ratings: List of tuples (tmdb_id, rating, is_anchor)
                     rating: 1 (like), -1 (dislike), 0 (neutral)
                     is_anchor: True if this is a key reference series
        weights: Custom feature weights (optional)

    Returns:
        dict: User profile containing:
            - liked_ids: List of liked series IDs (with anchors weighted)
            - disliked_ids: List of disliked series IDs
            - anchor_ids: List of anchor series IDs
    """
    liked_ids = []
    disliked_ids = []
    anchor_ids = []
    super_ids = []

    for rating_tuple in user_ratings:
        # Handle both (tmdb_id, rating) and (tmdb_id, rating, is_anchor)
        if len(rating_tuple) == 2:
            tmdb_id, rating = rating_tuple
            is_anchor = False
        else:
            tmdb_id, rating, is_anchor = rating_tuple

        if rating == RATING_SUPER_LIKE:
            # A favourite counts SUPER_LIKE_WEIGHT times in the mean and can
            # fill the top-3 part of blend50 on its own.
            liked_ids.extend([tmdb_id] * SUPER_LIKE_WEIGHT)
            super_ids.append(tmdb_id)
        elif rating == RATING_LIKE:
            liked_ids.append(tmdb_id)
            if is_anchor:
                anchor_ids.append(tmdb_id)
                # Add anchor again to give it double weight
                liked_ids.append(tmdb_id)

        elif rating == RATING_DISLIKE:
            disliked_ids.append(tmdb_id)

    logger.debug(
        "Profile: %d likes (%d anchors), %d dislikes",
        len(set(liked_ids)),
        len(anchor_ids),
        len(disliked_ids),
    )

    return {
        "liked_ids": liked_ids,  # May contain duplicates for anchors
        "disliked_ids": disliked_ids,
        "anchor_ids": anchor_ids,
        "super_ids": super_ids,
    }


def validate_user_ratings(user_ratings):
    """
    Validate that user has provided sufficient ratings.

    Args:
        user_ratings: List of rating tuples

    Returns:
        tuple: (is_valid, error_message)
    """
    if not user_ratings:
        return False, "No ratings provided"

    # Count likes and dislikes
    likes = sum(1 for r in user_ratings if r[1] in (RATING_LIKE, RATING_SUPER_LIKE))
    dislikes = sum(1 for r in user_ratings if r[1] == RATING_DISLIKE)
    total = likes + dislikes

    if likes < MIN_LIKES:
        return False, f"Need at least {MIN_LIKES} likes (got {likes})"

    if total < MIN_TOTAL_RATINGS:
        return False, f"Need at least {MIN_TOTAL_RATINGS} total ratings (got {total})"

    return True, None


# =====================================
# Dislike Exclusion
# =====================================


def get_exclusion_list(disliked_ids, candidate_ids, threshold=None):
    """
    Find series to exclude based on similarity to disliked series.

    Args:
        disliked_ids: List of disliked series IDs
        candidate_ids: List of candidate series IDs to check
        threshold: Similarity threshold for exclusion (default from config)

    Returns:
        set: Set of series IDs to exclude
    """
    if threshold is None:
        threshold = DISLIKE_EXCLUSION_THRESHOLD

    if not disliked_ids:
        return set()

    if USE_VECTORIZED:
        matrix = vectorized.get_matrix(list(candidate_ids) + list(disliked_ids))
        cols = np.array([matrix.index[c] for c in candidate_ids], dtype=np.int64)
        exclusion_set = set()
        for disliked_id in disliked_ids:
            sims = matrix.similarity_to(disliked_id)[cols]
            exclusion_set.update(
                c for c, s in zip(candidate_ids, sims, strict=True) if s >= threshold and c != disliked_id
            )
        return exclusion_set

    exclusion_set = set()

    for disliked_id in disliked_ids:
        # Calculate similarity to all candidates
        similarities = calculate_similarities_batch(disliked_id, candidate_ids)

        # Exclude any series too similar to this disliked series
        for candidate_id, similarity in similarities:
            if similarity >= threshold:
                exclusion_set.add(candidate_id)
                logger.debug(
                    "Excluding %s (similar to disliked %s: %.3f)", candidate_id, disliked_id, similarity
                )

    return exclusion_set


# =====================================
# Recommendation Calculation
# =====================================


def aggregate_similarities(similarities, method=None):
    """
    Combine a candidate's similarities to each liked series into one score.

    ``mean`` averages all of them. ``topK`` (e.g. ``top3``) averages only the K
    highest, so liking very different shows does not water down a candidate
    that is a close match for some of them.
    """
    if not similarities:
        return 0.0
    method = method or SCORE_AGGREGATION
    if method == "mean":
        return sum(similarities) / len(similarities)
    if method == "max":
        return max(similarities)
    if method.startswith("blend"):
        # blendNN: NN% top-3 average + the rest plain mean
        w = int(method[5:]) / 100
        return w * aggregate_similarities(similarities, "top3") + (1 - w) * (
            sum(similarities) / len(similarities)
        )
    if method.startswith("top"):
        k = max(1, int(method[3:]))
        best = sorted(similarities, reverse=True)[:k]
        return sum(best) / len(best)
    raise ValueError(f"Unknown score aggregation: {method}")


def group_likes_by_taste(liked_ids, sim_fn, threshold):
    """
    Split likes into taste groups: a like joins the first group that has a
    member at least ``threshold`` similar to it, otherwise starts a new one.
    """
    groups = []
    for like in dict.fromkeys(liked_ids):  # unique, order kept
        for group in groups:
            if any(sim_fn(like, other) >= threshold for other in group):
                group.append(like)
                break
        else:
            groups.append([like])
    return groups


def diversify_by_taste(scored, liked_ids, top_n, sim_fn, threshold=0.45, pool=200):
    """
    Re-rank so every taste group in the profile gets its share of the list.

    Each candidate belongs to the group of the like it is most similar to.
    Groups get slots in proportion to their size (at least one each), filled
    in score order; any slots left go to the best remaining candidates.
    """
    groups = group_likes_by_taste(liked_ids, sim_fn, threshold)
    if len(groups) < 2:
        return scored[:top_n]
    like_group = {like: i for i, g in enumerate(groups) for like in g}
    unique_likes = list(like_group)
    queues = [[] for _ in groups]
    for cid, score in scored[:pool]:
        nearest = max(unique_likes, key=lambda like: sim_fn(cid, like))
        queues[like_group[nearest]].append((cid, score))

    total = sum(len(g) for g in groups)
    quotas = [max(1, round(top_n * len(g) / total)) for g in groups]
    picked, picked_ids = [], set()
    for queue, quota in zip(queues, quotas, strict=True):
        for item in queue[:quota]:
            picked.append(item)
            picked_ids.add(item[0])
    for item in scored:
        if len(picked) >= top_n:
            break
        if item[0] not in picked_ids:
            picked.append(item)
            picked_ids.add(item[0])
    picked.sort(key=lambda x: x[1], reverse=True)
    return picked[:top_n]


def calculate_recommendation_scores(user_profile, candidate_ids, weights=None, aggregation=None):
    """
    Calculate recommendation scores for candidates based on user profile.

    Strategy:
    1. For each candidate, calculate similarity to every liked series
       (anchors are included twice, giving them more weight)
    2. Combine those similarities with ``aggregate_similarities``
    3. Multiply by the quality / binge-ability prior (recommender/quality.py)
    4. Sort by score descending

    Args:
        user_profile: User profile dict from build_user_profile()
        candidate_ids: List of candidate series IDs
        weights: Custom feature weights (optional)

    Returns:
        list: List of tuples (tmdb_id, score) sorted by score descending
    """
    liked_ids = user_profile["liked_ids"]  # Contains duplicates for anchors
    liked_set = set(liked_ids)

    if not liked_ids:
        return []

    if USE_VECTORIZED:
        return _scores_vectorized(liked_ids, candidate_ids, weights, aggregation)

    scores = []

    for candidate_id in candidate_ids:
        # Skip if candidate is in the liked list
        if candidate_id in liked_set:
            continue

        # Calculate similarity to each liked series (including anchor duplicates)
        similarities = []
        for liked_id in liked_ids:
            sim = calculate_weighted_similarity(candidate_id, liked_id, weights)
            similarities.append(sim)

        score = aggregate_similarities(similarities, aggregation) * quality.prior(candidate_id)
        scores.append((candidate_id, score))

    # Sort by score descending
    scores.sort(key=lambda x: x[1], reverse=True)

    return scores


def _scores_vectorized(liked_ids, candidate_ids, weights, aggregation):
    """Same scores as the loop in calculate_recommendation_scores, with numpy."""
    liked_set = set(liked_ids)
    cands = [c for c in candidate_ids if c not in liked_set]
    if not cands:
        return []
    matrix = vectorized.get_matrix(list(candidate_ids) + list(liked_ids))
    cols = np.array([matrix.index[c] for c in cands], dtype=np.int64)
    sims = np.vstack([matrix.similarity_to(like, weights)[cols] for like in liked_ids])
    agg = vectorized.aggregate_rows(sims, aggregation or SCORE_AGGREGATION)
    scores = [(c, float(a) * quality.prior(c)) for c, a in zip(cands, agg, strict=True)]
    scores.sort(key=lambda x: x[1], reverse=True)
    return scores


def get_recommendations(
    user_ratings, candidate_ids, filters=None, top_n=10, weights=None, with_percentile=False
):
    """
    Main recommendation function.

    Args:
        user_ratings: List of (tmdb_id, rating, is_anchor?) tuples
        candidate_ids: List of pre-filtered candidate series IDs
        filters: Filter dict (for logging/debugging)
        top_n: Number of recommendations to return
        weights: Custom feature weights (optional)

        with_percentile: Also return each pick's match percentile (see below)

    Returns:
        list: List of tuples (tmdb_id, score) - top N recommendations, or
        (tmdb_id, score, percentile) when ``with_percentile`` is set
    """
    # Validate ratings
    is_valid, error = validate_user_ratings(user_ratings)
    if not is_valid:
        logger.info("Not enough ratings: %s", error)
        return []

    # Build user profile
    user_profile = build_user_profile(user_ratings, weights)

    # Apply dislike exclusion
    exclusion_list = get_exclusion_list(user_profile["disliked_ids"], candidate_ids)

    # Remove excluded series (and the disliked series themselves) from candidates
    excluded = exclusion_list | set(user_profile["disliked_ids"])
    filtered_candidates = [cid for cid in candidate_ids if cid not in excluded]

    logger.debug(
        "Candidates: %d -> %d (excluded %d)",
        len(candidate_ids),
        len(filtered_candidates),
        len(exclusion_list),
    )

    # Calculate scores
    scores = calculate_recommendation_scores(user_profile, filtered_candidates, weights)

    # Return top N, with each leading sub-genre limited to its share of the likes
    if SUBGENRE_CAP == "proportional":
        top = cap_by_subgenre(scores, top_n, proportional_caps(user_profile["liked_ids"], top_n))
    elif SUBGENRE_CAP:
        top = cap_by_subgenre(scores, top_n, SUBGENRE_CAP)
    else:
        top = scores[:top_n]
    if with_percentile:
        return [(cid, score, match_percentile(scores, score)) for cid, score in top]
    return top


def proportional_caps(liked_ids, top_n):
    """Per sub-genre: how many picks it may take, from its share of the likes.

    cap = ceil(top_n x share of likes with that sub-genre) + 1, at least 2.
    A profile of 9 fantasy shows leaves fantasy uncapped; 3 police shows out
    of 19 likes allow about 4 police procedurals among 15 picks.
    """
    likes = list(dict.fromkeys(liked_ids))
    counts: dict[str, int] = {}
    for like in likes:
        for sub in get_series_tag_subgenres(like):
            counts[sub] = counts.get(sub, 0) + 1
    caps = {sub: max(2, math.ceil(top_n * n / len(likes)) + 1) for sub, n in counts.items()}
    return caps, 2  # caps per sub-genre, default for sub-genres none of the likes have


def cap_by_subgenre(scored, top_n, cap):
    """Best-first, skipping a pick once its leading sub-genre reached its cap.

    `cap` is a number, or (caps per sub-genre, default) from proportional_caps.
    The leading sub-genre is the first in taxonomy order. Skipped picks fill
    any places left at the end, so the list is always `top_n` long.
    """
    caps, default = cap if isinstance(cap, tuple) else ({}, cap)
    order = {s.slug: i for i, s in enumerate(SUBGENRES)}
    counts: dict[str, int] = {}
    picked, skipped = [], []
    for item in scored:
        subs = sorted(get_series_tag_subgenres(item[0]), key=lambda s: order.get(s, 99))
        lead = subs[0] if subs else None
        if lead is not None and counts.get(lead, 0) >= caps.get(lead, default):
            skipped.append(item)
            continue
        if lead is not None:
            counts[lead] = counts.get(lead, 0) + 1
        picked.append(item)
        if len(picked) == top_n:
            return picked
    return picked + skipped[: top_n - len(picked)]


def match_percentile(scores, score):
    """
    Share of compared candidates (0-99) that scored lower than ``score``.

    Raw scores are averages of similarities and sit in a narrow band (about
    0.28-0.37 in production), so "37% match" would undersell a top pick. The
    percentile says how a pick ranks against everything it was compared with.
    """
    if not scores:
        return 0
    lower = sum(1 for _, other in scores if other < score)
    return min(99, int(100 * lower / len(scores)))


# =====================================
# Utility Functions
# =====================================


def find_most_similar(tmdb_id, candidate_ids, top_n=10, weights=None):
    """
    Find the most similar series to a given series.
    Simple wrapper for TMDB-style "similar" functionality.

    Args:
        tmdb_id: Reference series ID
        candidate_ids: List of candidates to compare against
        top_n: Number of results to return
        weights: Custom feature weights (optional)

    Returns:
        list: List of tuples (candidate_id, similarity_score)
    """
    similarities = calculate_similarities_batch(tmdb_id, candidate_ids, weights)
    similarities.sort(key=lambda x: x[1], reverse=True)

    return similarities[:top_n]
