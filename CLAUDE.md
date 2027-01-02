# CLAUDE.md – Series Architect

Context for AI coding sessions. Keep it current. The owner (Aviel) reviews every change and must be able to explain it in a PM interview.

## What this is and why

Series Architect recommends TV series for viewers in Israel. The visitor likes 10 shows they know and gets 15 picks. The catalog has 1,560 series in English, Hebrew, Spanish and Japanese.

Aviel is a final-year Information Systems Engineering student applying for **Junior PM roles**, interviewing in about 2–3 months. The project is his PM portfolio piece, so the story matters as much as the code. A good change is one where we can say what problem it solves, how we measure it, and what we traded off.

The plan, by week (as of 2026-12-17):

| Week | Phase | Status |
| --- | --- | --- |
| 1–2 | Infrastructure, measurement, redesign, README | Done |
| Now | **Data and algorithm quality** (this phase) | In progress |
| 3–5 | Recruit 30 users (friends, word of mouth). 5–8 user interviews | Next |
| 6 | Analyse data and interviews, choose the next feature, write a PRD | |
| 7–8 | Build it; compare before/after on the main metric | |
| 9–10 | Final README, case study, demo video, CV lines, LinkedIn post | |

## Product decisions already made (don't silently undo them)

| Decision | Why |
| --- | --- |
| Content-based similarity, not collaborative filtering | No user base yet |
| 10 likes before recommendations (UI) | Weak profiles give weak picks. Hypothesis to test: this drives people away |
| Dislikes exclude look-alikes (similarity ≥ 0.7), not just penalise | One strong "no" is clearer as a filter |
| No score or "Top N%" shown on picks | Raw scores sit in 0.28–0.37; percentiles read "Top 1%" on almost every card. The API still returns `match_percentile` |
| Super like (gold star) = 3x a like, unlimited, counts toward the 10 | Owner's choice (2027-01-02). Eval on mixed profiles: starred taste 2.55 → 3.42 hits of 15, other taste 2.65 → 1.28 |
| No like/dislike on picks | Kept the picks screen simple. Main metric is now "opened a pick" |
| Landing and How it works fit one screen; picks fit one screen on desktop | Owner's design requirement |
| Like is green, dislike red; interface in English | Owner's choices |
| No session recordings, no ref links | Owner's choices |

## Architecture

```
src/series_architect/
├── config.py            # pydantic settings from env (.env locally)
├── db.py                # psycopg2 helpers: fetch_all, ...
├── etl/                 # TMDB ingestion
│   ├── tmdb.py          # fetch + upsert one series (English overview, Hebrew fallback)
│   ├── catalog.py       # CLI: series-catalog expand <lang> --pages N | repair
│   ├── genres.py        # IMDb ids + genres, sub-genres (keywords, embedding fallback) -> series_tags
│   ├── quality.py       # IMDb ratings, Wikidata awards -> quality_score, low_binge
│   ├── cowatch.py       # TMDB recommendations (40 per series) -> series_recs
│   ├── imdb.py          # IMDb dataset readers (most-voted series)
│   └── embeddings.py    # recompute all embeddings (sentence-transformers, ~470MB)
├── recommender/
│   ├── taxonomy.py      # 25 IMDb main genres, 46 sub-genres (keywords + descriptions)
│   ├── subgenres.py     # splits TMDB "Sci-Fi & Fantasy" by keywords (genre signal)
│   ├── constants.py     # FEATURE_WEIGHTS, MIN_LIKES=5, MIN_TOTAL_RATINGS=10, thresholds
│   ├── features.py      # per-series data cache, feature extraction
│   ├── similarity.py    # weighted similarity, user profile, scoring, match_percentile
│   ├── vectorized.py    # numpy scoring, identical to features.py (USE_VECTORIZED); tests/test_vectorized.py
│   ├── quality.py       # ranking prior: (1 + 1.0*quality) * (0.8 if low_binge)
│   ├── filters.py       # SQL filters for candidates
│   └── service.py       # public API: get_recommendations(), enrich_recommendations()
├── evaluation/benchmark.py  # compares our picks with TMDB "similar"
└── web/                 # Flask: routes.py, templates/, static/css/app.css, static/js/
```

Scoring: for each candidate, the weighted similarity to every liked series, combined as half the average plus half the average of the 3 closest (`SCORE_AGGREGATION = "blend50"`). Weights (tuned 2026-12-27, preset `cw25`): co-watch 0.25, keywords 0.25 (IDF-weighted, all keywords), embedding 0.13 (max(0, cosine)), genres 0.10, sub-genres 0.07, year 0.08, country 0.06, popularity 0.03, content rating 0.015, seasons 0.015. The aggregated score is then multiplied by the quality prior (`QUALITY_BOOST` 1.0, `LOW_BINGE_PENALTY` 0.2, `QUALITY_LANGUAGE_WEIGHT` 0.5: half raw quality, half percentile within the series' language), and the top 15 are taken with a proportional sub-genre cap (`SUBGENRE_CAP = "proportional"`). The rating page orders by log popularity × quality × 0.5 for low-binge (`RATING_PAGE_ORDER` in routes.py). The landing shows fixed `HERO_SERIES`. The genre signal uses TMDB genres with Sci-Fi & Fantasy split; the site displays and filters by the taxonomy's main genres (`series_tags`), falling back to TMDB names for untagged series.

Routes: `/` landing · `/how-it-works` · `/rate` · `/picks` (`/screen-3` redirects with a 301) · `/health` · `/api/get-series` · `/api/save-ratings` · `/api/get-recommendations` · `/api/series/<id>`.

## Commands

```bash
pip install -e ".[dev]"            # add ".[embeddings]" for the embedding model
pytest                              # must pass before any PR
ruff format src tests && ruff check src tests
flask --app "series_architect.web:create_app()" run --debug
series-catalog expand en --pages 5
series-catalog repair
python -m series_architect.etl.embeddings
python -m series_architect.evaluation.benchmark
```

## Infrastructure

- **Render** (free web service "Series Recommender"): auto-deploys `main`. Start command, set in the dashboard because the Procfile is ignored: `gunicorn --pythonpath src "series_architect.web:create_app()" --timeout 120 --workers 1`. Env vars: `DB_*`, `TMDB_TOKEN`, `POSTHOG_PROJECT_TOKEN`, `POSTHOG_HOST` (`SECRET_KEY` may still be missing).
- **Supabase** (free Postgres). It pauses after about a week idle. For GitHub runners use the Session pooler host (IPv4).
- **GitHub Actions**:
  - `ci.yml` runs tests.
  - `keep-alive.yml` pings `/health` every 10 minutes. It fails if the DB is down or the catalog has fewer than 100 series, and the failure emails the owner.
  - `catalog-refresh.yml` runs weekly (Mondays 02:17 UTC): `repair --scope active` (still airing or aired in the last year; `--scope all` on the first Monday of the month), new series, IMDb top 1,000, best-known Hebrew series, embeddings, genres, quality, co-watch. The full run took 5.5 h of its 340-minute timeout on 2026-12-28.
  - `genres-enrich.yml` (manual): rebuild `series_tags`, then quality and low-binge columns. `catalog-audit.yml` and `evaluate.yml` (manual) are read-only reports.
- **PostHog** (EU, project 402752): [dashboard](https://eu.posthog.com/project/402752/dashboard/1222020). Every insight excludes the owner's own distinct_id `01a27ed5-bf1d-7b4e-abea-6b7d8ffe8aaa`.

## Analytics events (browser, `track()` in `_analytics.html`)

`landing_viewed`, `landing_cta_clicked`, `how_it_works_viewed`, `rate_viewed`, `filter_menu_opened`, `filters_applied`, `series_rated` (`rating`: 1 like, 2 super like, -1 dislike, 0 removed; `likes_count` includes super likes; `ratings_count`), `rating_threshold_reached`, `series_details_opened`, `recommendations_viewed`, `recommendation_opened` (`position`).

- **Main metric:** the share of visitors who saw their picks and opened at least one.
- **Funnel:** landing → rate → first rating → 10 likes → picks → opened a pick.

If you rename an event, update the dashboard too.

## Known data and algorithm issues (this phase's backlog)

1. **Scores were compressed (0.28–0.37) and nearly flat.** First round done (blend50 + new weights, recall@15 +19%). Averaging similarity over all likes washes out the signal when likes are diverse. Ideas to evaluate: max or top-k similarity instead of the mean, clustering likes into taste groups, re-weighting features, popularity calibration.
2. **Overview language (decided 2026-12-18: English).** `tmdb.py` now prefers the English overview, with Hebrew as a fallback. Rows switch to English on `series-catalog repair`, and the embeddings must be recomputed afterwards. This changes the embedding input, so compare recommendations before and after.
3. **Some series have no `vote_average`.** They were loaded before that field existed. `series-catalog repair` fixes it (needs DB access).
4. **The like threshold differs between layers.** The UI needs 10 likes; the engine needs 5 likes and 10 ratings in total.
5. **Catalog balance** (audit 2026-12-24, workflow `catalog-audit.yml`): en 404, he 292, es 69, ja 29. **180 series (23%) have no keywords**, the 45% signal, so they are matched on genres and embeddings only. 43 have no genres, 13 no overview, 6 no poster. `title_he` falls back to the original title (28 Spanish/Japanese).
6. **Offline evaluation exists** (`evaluation/offline.py`, workflow `evaluate.yml`, results in README). Run it before and after any algorithm change. `mean@v1` is the pre-tuning baseline. Next ideas: hold out a test split to avoid tuning on the reported set; TMDB recommendations as a feature; a stronger English embedding model (embeddings are the weakest signal now).
7. **Genres** (README, third round). `series_tags` holds main genres (IMDb names; IMDb dataset + TMDB mapped) and sub-genres (keywords, max 3; embedding fallback at the threshold where its precision on keyword-labeled series is ≥ 60%). Switches in constants: `USE_SUBGENRES` (TMDB Sci-Fi split in the genre signal), `USE_TAXONOMY_GENRES` (off: IMDb-style genres cut recall ~16%), `USE_TAXONOMY_SUBGENRES`. Eval modes: `~tmdb`, `~sfsplit`, `~hybrid` (production), empty (full taxonomy); preset `v2` = weights before sub-genres. IMDb data is non-commercial only and must be credited (README Attribution). Ideas: per-language eval (Hebrew series barely appear in the TMDB-based test set); tune sub-genre keyword lists; a stronger embedding model would help the fallback.

8. **Quality prior** (README, fourth round). `series.quality_score` = half a Bayesian IMDb rating (prior 5,000 votes) and half log awards (Wikidata P166 wins + 0.25 × P1411 nominations). `low_binge` = Talk-Show / News / Reality-TV / Game-Show, kids cartoons, TMDB Kids. Eval suffix `+q<boost>b<penalty>` (`+q0b0` = none); new metrics: award winners, low-binge share and mean quality in the top N. Awards are thin for Hebrew series (9 of 292). The catalog includes award-show broadcasts (Golden Globe Awards, AVN Awards) that should probably be removed.

9. **Fifth round (2026-12-26).** Fixed: preload did not select `embedding` (signal was always 0); keywords used 10 arbitrary ids (now IDF over all). Added co-watch (`series_recs`, `calculate_cowatch_similarity`), proportional caps. Eval: seeds' own TMDB lists are blocked (`EVAL_BLOCKED`), but recall is still inflated by co-watch, so read the showcase profiles (`docs/eval/showcase.json`) and `python -m series_architect.evaluation.diagnose`. Flags: `!kwtop10`, `!embzero`, `!embhalf`, `!pcap`, `!cap<N>`; preset `v3` = weights before co-watch. Broad profiles (20 likes) exist but only ~10 get built; raise the attempt count if needed.

10. **Award badges.** `series.major_awards` (jsonb, e.g. {"Emmy": 4, "Golden Globe": 1}) counts Wikidata P166 wins whose award label starts with a prestigious family (`MAJOR_AWARDS` in etl/quality.py; Daytime Emmys and genre awards excluded). The picks screen shows a trophy on the poster and an "Emmy winner · ..." line (no counts: Wikidata is incomplete) in the top pick and the details modal; nothing shows when the column is empty.

11. **Hidden series.** `series.excluded` (set by etl/quality.py `is_award_show`: award-show keywords, or an awards-style title without a scripted genre) hides award-ceremony broadcasts from every candidate query (`filters.build_filter_query`). Reversible; the eval catalog still includes them.

12. **Performance.** Production scores through `vectorized.CatalogMatrix` (built once per cache load, for the whole catalog, by `service.warm_up()` from `/health`). Any new feature must be added to both `features.calculate_weighted_similarity` and `CatalogMatrix.similarity_to`; `test_vectorized.py` fails if they differ. The offline eval still uses the scalar path. Profile with `evaluation/profile_request.py` (runs in `evaluate.yml`).

## How to work here

- Branch, open a PR, wait for CI, and merge **only when the owner says so**. Merging to `main` deploys to production.
- Measure before and after any algorithm change on real data, and report the numbers in the PR.
- Keep the README's decisions table and changelog current. The README is part of the portfolio.
- Talk to the owner in Hebrew. Code, commits, PRs and the README are in English.
- The owner prefers multiple-choice questions when a decision is his.
