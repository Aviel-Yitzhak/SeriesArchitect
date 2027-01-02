# Series Architect

**Tell it what you like and get TV series picked for your taste, from a catalog built around what Israeli viewers can stream.**

**[Try it live → series-recommender.onrender.com](https://series-recommender.onrender.com/)**
<sub>Free hosting: the first load after a quiet spell can take up to a minute.</sub>

![Landing page](docs/screenshots/landing.jpg)

---

## The problem

Choosing the next series takes longer than it should. Every streaming service recommends only from its own library, while most Israeli households pay for two or three (Netflix, Disney+, HOT, yes, Apple TV+...). "Similar titles" lists often go by genre alone, so liking *Breaking Bad* gets you every crime drama. And on top of all that, you still have to work out where a show is actually available.

## Who it's for

People in Israel who watch series on more than one service, know what they like, and want a short list of good candidates without scrolling three apps.

## How it works

1. **Narrow it down (optional).** Filter chips for language (English, Hebrew, Spanish, Japanese, Other), decade and genre stay pinned while you scroll.
2. **Rate what you know.** Thumbs up (green) or down (red) on series you've watched, or a gold star for an all-time favourite. A star counts as a like toward the 10, and weighs three times as much in the picks. A progress bar tracks your likes.
3. **Get 15 picks.** The top pick gets a card of its own, and every pick opens a details window.

![Rating screen: like or dislike series you know](docs/screenshots/rate.jpg)

![Recommendations: a top pick and 14 more; a trophy marks award winners](docs/screenshots/recommendations.jpg)

Under the hood, every series in the catalog (currently 1,567) is compared with each series you liked, on ten signals. A candidate's score is half its average similarity to your likes and half its similarity to the 3 closest ones.

| Signal | Weight | Why it's there |
| --- | --- | --- |
| Co-watching | 25% | TMDB's "viewers also watched": tells a prestige drama from a procedural with a similar premise |
| Keywords | 25% | Specific themes (heist, small town, anti-hero); rare keywords count more than common ones |
| Semantic similarity of the plot and themes | 13% | Catches tone and premise that genre tags miss |
| Genres | 10% | The baseline signal (TMDB, with Sci-Fi and Fantasy split) |
| Sub-genres | 7% | 46 IMDb-style sub-genres such as Space Sci-Fi, Legal Drama or Telenovela (see below) |
| Release year | 8% | Production style changes over the decades |
| Country of origin | 6% | Language and storytelling traditions |
| Popularity | 3% | Keeps niche fans away from blockbusters, and the other way round |
| Age rating | 1.5% | A family show is a poor match for a violent one |
| Number of seasons | 1.5% | Commitment level |

Two small adjustments are then applied to the score (`recommender/quality.py`):

- **Quality boost, up to +100%.** It is based on a vote-weighted IMDb rating and on awards from Wikidata (Emmys, Golden Globes, BAFTAs, the Israeli TV Academy and others): wins count fully, nominations count a quarter.
- **Low-binge penalty, -20%.** It applies to talk shows, news, kids' shows, reality and game shows. They stay in the catalog, just lower down.

- **Variety cap.** No sub-genre takes more of the 15 picks than its share of your likes, plus one. With 3 police shows among 19 likes, at most 4 police procedurals come back; with 9 fantasy likes, fantasy is not limited.

Similarity still decides; the adjustment reorders shows that are already close matches. The rating page uses the same idea, so it no longer opens with late-night talk shows.

Series that are too similar to something you **disliked** (similarity of 0.7 or more) are removed, even if they score well otherwise.

Picks are shown in rank order with no score on them. Raw scores are averages of similarities and sit in a narrow band (about 0.28 to 0.37 in production). A percentile label ("Top 1%") was tried, but almost every pick read 1% or 2%, so it told users nothing. The engine still returns `match_percentile` for analysis.

## Algorithm evaluation

Changes to the algorithm are measured offline before they ship (`python -m series_architect.evaluation.offline`, or the **Evaluate recommendations** workflow).

**How it works.** TMDB's "recommendations" for a series list the shows that people who watched it also watched. For 77 popular seeds, the engine gets part of that list as likes, the rest is hidden, and we check how much of the hidden part comes back in our top 15. That gives 77 *single-taste* profiles. Another 60 *mixed-taste* profiles combine 5 likes from each of two seeds in different genres.

**First tuning round (2026-12-24).** Two changes, chosen from 14 variants:

1. **Score = half average, half top 3.** A candidate used to be scored on its average similarity to all 10 likes, which blurs a varied taste. Now half of the score comes from its 3 closest likes.
2. **Feature weights.** The evaluation showed that keywords predict what people watch next far better than plot embeddings. Keywords went from 20% to 45% and embeddings from 30% to 15%. Raising embeddings to 50% made results worse, and removing popularity hurt as well.

| Metric (top 15) | Before | After | Change |
| --- | --- | --- | --- |
| Recall, all profiles | 29.6% | 35.2% | +19% |
| Recall, single taste | 36.9% | 41.4% | +12% |
| Recall, mixed taste | 20.3% | 27.1% | +34% |
| Profiles with at least one hit | 85.4% | 91.2% | +5.8 pts |
| nDCG (rank-aware) | 0.199 | 0.244 | +23% |
| List similarity (lower = more varied) | 0.386 | 0.316 | more varied |

**Caveats.** The weights were chosen on the same 137 profiles they are reported on, so the gain is probably somewhat optimistic. TMDB co-watching is a proxy for taste, not a ground truth. A re-ranking that reserves slots for each taste group made lists more varied and better balanced, but lowered recall, so it was not shipped.

**Second round: sub-genres (2026-12-24).** TMDB has one TV genre for science fiction *and* fantasy, and none for superheroes, so on genre Doraemon and Game of Thrones were identical. A test on the live site showed it: a profile of 9 fantasy shows got only 2 fantasy picks out of 15, next to Star Trek and Supergirl. The fix splits "Sci-Fi & Fantasy" into Sci-Fi, Fantasy, Superhero and Supernatural, using TMDB keywords (`superhero`, `dragon`, `space travel`, ...). 117 of the 139 series in that genre get at least one sub-genre; the rest keep the merged genre. A new metric, **sub-genre purity**, uses 18 profiles of 9 likes from a single sub-genre and counts how many of the 15 picks share it.

| Metric (top 15) | Before | After | Change |
| --- | --- | --- | --- |
| Sub-genre purity | 47.4% | 81.5% | +34 pts |
| ...fantasy profiles | 26.7% | 63.3% | |
| ...superhero profiles | 60.0% | 81.1% | |
| Recall, all profiles | 35.2% | 35.9% | +2% |
| nDCG | 0.244 | 0.258 | +6% |

Purity uses the same keyword labels that the fix adds, so it is partly self-confirming; the recall column, whose ground truth is independent, is the check that nothing got worse. Supernatural had only 8 single-sub-genre series, too few for test profiles.

**Third round: a genre taxonomy (2026-12-24).** TMDB has 16 TV genres, too few to tell a legal drama from a medical one, and 155 of the 292 Hebrew series have no keywords at all, so the strongest signal is missing for them. Two layers, modelled on IMDb, were added (`recommender/taxonomy.py`, `etl/genres.py`):

1. **Main genres** in IMDb's 25 names (Sci-Fi and Fantasy separate, Horror, Thriller, Romance, Sport...), from IMDb's non-commercial dataset (736 of 794 series matched) plus TMDB's genres mapped onto them. IMDb's dataset keeps only three genres per title, often the first three alphabetically, which is why TMDB fills in.
2. **46 sub-genres** in the spirit of IMDb's "interests", which IMDb does not publish. They come from TMDB keywords (at most 3 per series). For series without matching keywords, the overview embedding is compared with a one-line description of each sub-genre, within the series' main genres. Before using it, its accuracy was measured on series whose keywords give the answer: 61% correct at the chosen threshold, against 16% for a random pick among the allowed sub-genres. It labels 60% of the series that keywords miss. 661 of 794 series now have a sub-genre, and 187 of 292 Hebrew series (74 from keywords alone).

| Variant (top 15) | Recall | Mixed-taste recall | Hit | nDCG | Sub-genre purity |
| --- | --- | --- | --- | --- | --- |
| Before (TMDB genres, Sci-Fi split) | 35.9% | 27.4% | 90.5% | 0.258 | 34.2% |
| IMDb-style main genres + sub-genres at 10% | 29.8% | 22.3% | 87.6% | 0.228 | 59.4% |
| **TMDB genres + sub-genres at 10% (shipped)** | 35.5% | 28.2% | 92.7% | 0.260 | 58.2% |
| TMDB genres + sub-genres at 20% | 34.1% | 26.7% | 92.7% | 0.248 | 69.4% |

Purity here uses 128 profiles over 32 sub-genres (9 likes that share one sub-genre each).

What this showed:
- Putting IMDb's main genres in the genre signal **cut recall by about 16%**. Two likely reasons: the combined lists are broad (many shows become Action, Adventure, Drama), and the ground truth comes from TMDB, so TMDB's own genres line up with it better. The engine therefore keeps TMDB genres, and the site *shows* the IMDb-style genres, where they are clearer to people.
- The sub-genre signal at 10% keeps recall within about 1% of before. Hit rate and mixed-taste recall rise slightly, and sub-genre purity goes from 34% to 58%. A heavier weight buys more purity with a real loss of recall.
- Purity is measured with the same labels the signal uses, so it overstates the gain. Recall is the independent check.

**Fourth round: quality and binge-ability (2026-12-24).** Two problems: award-winning, highly rated shows had no advantage over weak ones that were just as similar, and the rating page opened with *Watch What Happens Live*, *The Tonight Show*, *Doraemon* and *The Daily Show*, which are popular but are not shows people binge.
- **Quality data:** IMDb ratings from IMDb's non-commercial dataset matched 727 series. Wikidata had award statements for 149 series, only 9 of them Hebrew.
- **Quality score:** half a vote-weighted IMDb rating and half awards. It reaches 1.0 for *Game of Thrones*, *Breaking Bad*, *The Sopranos* and *Chernobyl*.
- **Low binge:** 148 series are marked low-binge.

| Prior (boost / penalty) | Recall | Hit | Award winners in top 15 | Low-binge in top 15 | Mean quality |
| --- | --- | --- | --- | --- | --- |
| None | 33.9% | 92.6% | 24.2% | 14.5% | 0.32 |
| 10% / 15% | 32.8% | 94.1% | 31.6% | 10.3% | 0.37 |
| **15% / 15% (shipped)** | 33.2% | 94.1% | 34.9% | 10.0% | 0.39 |
| 10% / 30% | 32.6% | 93.4% | 32.2% | 5.0% | 0.38 |
| 30% / 30% | 31.1% | 91.2% | 43.8% | 4.1% | 0.46 |

The shipped setting lifts award winners in the top 15 by about 44% and cuts low-binge shows by about a third. The cost is 2% of recall (TMDB's co-watching data also links talk shows to other talk shows), and the hit rate rises. A heavier penalty is an easy switch (`LOW_BINGE_PENALTY`) if interviews show people still see too many of these. Awards favor English series: Wikidata has awards for only 9 of the 292 Hebrew series.

**Catalog coverage (2026-12-26).** The catalog had been filled from TMDB's "popular" lists, which follow what is trending this week: talk shows, daily soaps and kids' shows. Acclaimed series that ended years ago were missing, Mr. Robot among them. Against IMDb's most-voted TV series (`evaluation/coverage_audit.py`), the catalog held 78% of the top 100, 45% of the top 500 and 30% of the top 1,000. The refresh now adds every missing series from IMDb's top 1,000 (looked up in TMDB by IMDb id), plus the 200 Hebrew series with the most TMDB votes, because Israeli shows have few IMDb votes. Series in languages beyond the four main ones are now in, behind an "Other" language filter.

**Fifth round: two bugs and a co-watch signal (2026-12-26).** The owner tried 19 varied favourites (Game of Thrones, Breaking Bad, The Office, Severance, Lucifer...) and got back 9 network police procedurals (Bones, Castle, The Mentalist...). A per-feature breakdown of the scores (`evaluation/diagnose.py`) found two bugs and one structural problem:

1. **The embedding signal was always 0 in production.** The bulk loader did not select the embedding column, so the semantic similarity of the overviews never counted. Every weight tuned before this round was tuned without it.
2. **Keywords used 10 arbitrary keywords per series.** In practice these were the lowest-id ones, i.e. the oldest and most generic ("police", "murder"). The fix uses all keywords, weighted by inverse document frequency, so sharing "cartel" counts more than sharing "police".
3. **Averaging over many likes rewards shows that are a bit like everything.** 9 of the 19 likes involve crime, so a generic procedural is moderately similar to half the list. Content features cannot see the difference between a serialized prestige drama and a procedural with a similar premise. What people watch together can: Breaking Bad's viewers go on to Better Call Saul, Ozark and Narcos, not Castle.

The fix adds a **co-watch signal** from TMDB's recommendations (`etl/cowatch.py`, 40 per series) and a **proportional variety cap**. The quality boost was raised to keep award winners in the top 15.

| Variant (top 15) | Recall | Broad (20 likes) | Tastes represented | Hit | nDCG | Award winners | Mean quality |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Before (bugs, no co-watch) | 33.6% | 12.7% | 40% | 90.3% | 0.252 | 36.7% | 0.41 |
| Bugs fixed | 33.3% | 15.0% | 53% | 90.3% | 0.262 | 38.0% | 0.41 |
| **+ co-watch 35%, quality +50%, variety cap (shipped)** | 51.8% | 26.9% | 75% | 96.8% | 0.443 | 40.4% | 0.45 |

**The recall gain is overstated.** The ground truth also comes from TMDB's recommendations. To keep it from leaking, the co-watch signal may not read the test seeds' own lists, but the likes' lists are still correlated with them. The fair reading: co-watch is a strong, real signal, and the size of the jump is an upper bound. The human check is the showcase profiles in `docs/eval/showcase.json`, printed title by title in every eval run. On the owner's 19 likes, police procedurals fell from 9 of 15 picks to 1, and Ozark, House of Cards, Narcos, The Witcher and A Knight of the Seven Kingdoms came in. The catalog expansion of the same day (IMDb's 1,000 most-voted series) should improve this further.

**Retuning on the full catalog (2026-12-27).** With the catalog at 1,560 series, the co-watch signal at 35% let lesser shows from TMDB's lists crowd out acclaimed ones. Only 29% of the top 15 were award winners, against 55% for the old algorithm on the same catalog.

| Variant (top 15, 206 profiles) | Recall | Hit | Award winners | Mean quality |
| --- | --- | --- | --- | --- |
| Old algorithm (bugs, no co-watch) | 21.0% | 80.1% | 55.1% | 0.54 |
| Co-watch 35%, quality boost up to +50% | 45.1% | 97.6% | 29.3% | 0.39 |
| **Co-watch 25%, quality boost up to +100% (shipped)** | 35.7% | 95.6% | 54.0% | 0.55 |

The shipped mix keeps the old share of award winners and quality, with 1.7 times the recall. Award-ceremony broadcasts (Golden Globe Awards, AVN Awards) are now hidden from the rating page and the picks (`series.excluded`, reversible).

**Hebrew series (2026-12-27).** The main test set is seeded by the 200 most popular series, almost all English, so Hebrew series were barely tested. 78 profiles seeded by the most popular Hebrew series show the gap:

| Profiles (top 15) | Recall | Hit | Hebrew share of picks |
| --- | --- | --- | --- |
| All seeds | 34.9% | 93.8% | |
| Hebrew seeds, old algorithm | 11.6% | 47.4% | 3.7% |
| Hebrew seeds, current | 21.9% | 66.7% | 6.2% |

The current algorithm is better for Hebrew seeds too, but clearly weaker than for English ones. On a hand-made profile of Israeli hits (Fauda, Shtisel, Tehran...), the old algorithm returned mostly Israeli shows, while the current one leads with Mr. Robot, Homeland and Bridgerton. The likely cause is that Israeli shows have few IMDb votes and almost no awards on Wikidata, so the quality boost favours English shows.
**Quality relative to language (2026-12-27).** Israeli shows have few IMDb votes and almost no awards on Wikidata, so the quality boost favoured English shows. The quality the boost uses is now half the raw score and half the series' percentile *within its own language*, so the best Israeli shows are boosted like the best of their language.

| Language weight | Recall (all) | Award winners | Hebrew seeds: recall | Hebrew seeds: Hebrew share of picks |
| --- | --- | --- | --- | --- |
| 0 (before) | 35.1% | 54.2% | 21.9% | 6.0% |
| **0.5 (shipped)** | 34.5% | 51.8% | 20.2% | 10.9% |
| 0.7 | 34.4% | 50.7% | 20.2% | 12.7% |

On the Israeli showcase, Israeli shows now lead (Unchained, When Heroes Fly, Shababnikim). Recall for Hebrew seeds dips slightly because TMDB's lists for Israeli shows point mostly to English ones. Picks that match where the viewer is from were judged worth that. Interviews with Israeli users should test this.

**Speed (2026-12-27).** After the catalog doubled, the picks for a 19-like profile took 15.6 seconds on the live site, with nothing on screen but a spinner. Profiling one request (`evaluation/profile_request.py`, on a GitHub runner) found where the time went:

| Step | Before | After |
| --- | --- | --- |
| Scoring 29,000 pairs | 3.2 s | 0.02 s |
| Database round-trips per request | 5 | 1 |
| Whole request, warm cache | 4.8 s | 0.3 s |

- **2.0 s was one line.** The keyword signal recomputed the largest IDF over every keyword on each of the 29,000 pair calls. It is now computed once per load.
- **Scoring is vectorized.** `recommender/vectorized.py` scores one liked show against the whole catalog in a few numpy operations: Jaccard through binary matrices, IDF overlap through an inverted index, a dense co-watch matrix, and one matrix-vector product for the embeddings. A test checks it pair by pair against the original feature functions, for every keyword and embedding mode, so the picks are identical.
- **Enrichment reads from memory.** Tags, Hebrew titles and awards now come from the caches instead of extra queries.
- **The cache warms itself.** `/health`, which the keep-alive workflow calls every 10 minutes, reloads the catalog and builds the matrix in the background, so no visitor pays for the 6-hour cache refresh.

## Product decisions

| Decision | Why | Trade-off |
| --- | --- | --- |
| **Content-based, not collaborative filtering** | There is no user base to learn from yet. Content similarity works from the first visitor. | Less serendipity: it won't surface "people like you also loved..." surprises |
| **Ask for ratings first, no sign-up** | Zero friction to try it, and there's no account data to protect | Ratings live in the session only; nothing is remembered between visits |
| **A minimum number of likes before recommending** | Fewer likes produce a noisy profile and weak picks | Possible drop-off before users see any value. This is the first hypothesis I'm testing (below). |
| **No match score on picks** | The raw score spans only 0.28 to 0.37, and a percentile showed "Top 1%" on nearly every card | Users can't tell how strong a pick is; the order carries that |
| **No like/dislike on picks (for now)** | Keeps the picks screen clean and on one screen | No direct quality signal: opening a pick's details is used as a proxy until a lighter feedback mechanism is designed |
| **A landing page before rating** | Visitors arrived straight on a grid of posters with no explanation of what they were doing or why | One more step before value, measured in the funnel (`landing_viewed` → `rate_viewed`) |
| **Show IMDb-style genres, score on TMDB genres** | Users read "Crime · Drama" and "Legal Drama" more easily than TMDB's merged labels. In scoring, IMDb's genres lowered recall by about 16% | Two genre systems to keep in sync (the weekly refresh rebuilds both) |
| **Quality and binge-ability nudge the ranking, never filter** | Acclaimed, binge-able shows are what most visitors are looking for | Lesser-known and Hebrew shows have fewer awards on record, so they gain less from the boost |
| **Co-watching as the strongest signal** | It is the only signal that separates a prestige drama from a look-alike procedural | It depends on TMDB's recommendation quality, and it inflates our offline metric, so picks are also judged by hand on fixed profiles |
| **Variety capped by the share of your likes** | Varied likes should get varied picks; a single-taste profile is not limited | A less similar show can replace a more similar one |
| **A super like (gold star) weighs 3x a like, with no limit** | Ten equal likes can't say "this one is my favourite". The star lets the strongest taste lead | On mixed profiles it trades variety for focus: 3x moved hidden shows of the starred taste from 2.55 to 3.42 of 15, and cut the other taste from 2.65 to 1.28 (overall recall 36.3% → 32.8%). 2x gave nearly the same gain (3.37) with a smaller loss (1.72). Unlimited stars that cover every like change nothing |
| **Dislikes exclude rather than subtract** | One strong "no" ("never show me sitcoms") is clearer as a filter than as a small penalty | Can over-exclude near neighbors of a single dislike |
| **Israeli streaming availability in the catalog** | Knowing *where* to watch is half of deciding *what* to watch | Availability data is collected but not yet shown (see roadmap) |

## What I measure

Product analytics run on PostHog, with events sent from the browser so that each visitor's steps link into one funnel. There are no session recordings, and Do Not Track is respected.

- **Main metric: the share of visitors who see their picks and open at least one.** It is a proxy for interest in the picks. Direct like/dislike feedback on picks was removed to keep that screen simple, so pick quality is also explored in user interviews.
- **Activation funnel:** landing → filters → rating → reaching the like threshold → seeing recommendations. It shows where people give up.

Every 10 minutes an automated health check confirms that the site, the database and the catalog are up, and it emails me when one isn't. It was added after I found that the live site had been running an old version for two weeks without anyone noticing (details in the changelog below).

## Roadmap

**Now: learning from users.** I'm collecting funnel data and running short interviews with users. The hypotheses being tested:

1. Requiring 10 likes before any recommendation drives people away.
2. "Where can I watch it?" matters as much as the pick itself.
3. Picks are too predictable (series users already know).
4. Nothing brings users back for a second visit.

**Next:** the feature with the strongest evidence from that research. The leading candidates are showing Israeli streaming availability on every pick and a shorter onboarding. It will come with a written PRD and a before/after comparison of the main metric.

**Later:** saved lists and accounts, collaborative signals once there are enough users, and regions beyond Israel.

## Known limitations

- **Streaming availability isn't displayed yet.** The details view shows "Check availability" even though the data exists in the database.
- **Some series show "No rating yet"** where the TMDB score hasn't been loaded. The weekly catalog refresh fills it in.
- **The like threshold differs between layers.** The interface asks for 10 likes; the engine needs 5 likes and 10 ratings in total.
- **Plot summaries were stored in Hebrew** for most series. The ETL now prefers English (Hebrew only as a fallback); existing rows switch on the next catalog refresh.
- **Ratings are kept per session**, so there is no history between visits.

## How this was built

I defined the problem, made the product decisions and set what gets measured. I built the implementation with an AI coding assistant (Claude), reviewing every change before it was merged. Each decision above is mine to explain and defend.

![Details view](docs/screenshots/details.jpg)

---

## Technical overview

A three-layer Flask application:

```
Browser (HTML/CSS/JS, PostHog) ──► Flask web layer ──► Recommendation engine ──► PostgreSQL (Supabase)
                                                               ▲
                              TMDB API ──► ETL (catalog, embeddings) ──┘
```

**Stack:** Python 3.11, Flask, NumPy, PostgreSQL (Supabase), pgvector embeddings (sentence-transformers), gunicorn on Render, GitHub Actions (CI, health check, weekly catalog refresh), PostHog.

```
src/series_architect/
├── config.py, db.py, logging_config.py, posthog_logs.py
├── etl/            # TMDB ingestion: tmdb.py, catalog.py (CLI), embeddings.py
├── recommender/    # service.py (public API), similarity.py, features.py, filters.py, constants.py
├── evaluation/     # benchmark.py: compares results with TMDB "similar"
└── web/            # Flask app factory, routes (incl. /health), templates, static
tests/              # pytest suite
.github/workflows/  # ci.yml, keep-alive.yml, catalog-refresh.yml
```

Algorithm parameters (weights, thresholds, minimum ratings) live in `src/series_architect/recommender/constants.py`.

### Running locally

Prerequisites: Python 3.11+, PostgreSQL 15+ with pgvector, and a free [TMDB API](https://www.themoviedb.org/settings/api) read access token.

```bash
git clone https://github.com/aviel-yitzhak/SeriesArchitect.git
cd SeriesArchitect
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env               # fill in DB_*, TMDB_TOKEN, SECRET_KEY (PostHog optional)

series-catalog expand en --pages 5 # top 100 English-language series
series-catalog repair              # refresh every stored series
pip install -e ".[embeddings]" && python -m series_architect.etl.embeddings   # optional, ~470MB model

flask --app "series_architect.web:create_app()" run --debug
```

Development:

```bash
pytest                 # tests
ruff format src tests  # format
ruff check src tests   # lint
python -m series_architect.evaluation.benchmark   # compare with TMDB "similar"
```

### Changelog

| Date | Change |
| --- | --- |
| 2027-01-02 | Super like: a gold star between like and dislike on the rating page. Counts as a like toward the 10 and weighs 3x in scoring (`RATING_SUPER_LIKE = 2`, `SUPER_LIKE_WEIGHT = 3`). The offline eval reports how far stars pull mixed profiles toward the starred taste. |
| 2026-12-30 | Weekly refresh re-fetches only active series (still airing or aired in the last year), with 4 parallel TMDB fetchers; a full refresh runs on the first Monday of the month. The full weekly run had reached 5.5 of its 5.7-hour limit. Award line shows "Emmy winner" without counts. |
| 2026-12-27 | Speed: picks for a 19-like profile went from 15.6 s on the live site to well under a second of compute. Vectorized scoring (numpy), a cached IDF maximum, enrichment from memory, and a background cache warm-up. |
| 2026-12-27 | Quality boost relative to language (half raw score, half percentile within the series' language): Hebrew share of picks for Hebrew-seeded profiles 6% → 11%. |
| 2026-12-27 | Privacy page (`/privacy`, linked from the landing footer); How it works copy updated. Offline eval: Hebrew-seeded profiles and an Israeli showcase. |
| 2026-12-27 | Algorithm: co-watch 35% → 25%, quality boost up to +100%; award winners in the top 15 back from 29% to 54%. Award-ceremony broadcasts hidden. |
| 2026-12-26 | Picks: a trophy on the poster of every series that won a prestigious TV award (Primetime Emmy, Golden Globe, BAFTA TV, International Emmy, Peabody, Israeli TV Academy), and "Emmy winner · Golden Globe winner" in its description (no counts, since Wikidata's award lists are incomplete). Data from Wikidata. |
| 2026-12-26 | Catalog: IMDb's 1,000 most-voted series and the best-known Hebrew series added (was 30% of IMDb's top 1,000); "Other" language filter. |
| 2026-12-26 | Algorithm: fixed embedding (never loaded) and keyword (10 arbitrary keywords) bugs; added co-watch signal (TMDB recommendations, 35%), proportional variety cap, quality boost up to +50%. |
| 2026-12-24 | Ranking: quality boost (IMDb rating + Wikidata awards, up to +15%) and low-binge penalty (talk, news, kids, reality; -15%) on picks and the rating page. Landing shows six all-time great series. |
| 2026-12-24 | Genres: IMDb main genres and 46 sub-genres (keywords, with an embedding fallback) shown on the site and filterable; sub-genres added to scoring at 10%. Recall about the same, sub-genre purity 34% → 58%. |
| 2026-12-24 | Algorithm: "Sci-Fi & Fantasy" split into four keyword-based sub-genres; sub-genre purity 47% → 82%. Read-only catalog audit workflow. |
| 2026-12-24 | Algorithm: offline evaluation added; scoring blends average and top-3 similarity; keywords weighted up, embeddings down. Recall@15 +19%. |
| 2026-12-18 | Catalog refresh with English overviews; 790 series. |
| 2026-12-17 | Picks page simplified: no like/dislike buttons and no match label on picks. 15 picks on one screen, at `/picks`. |
| 2026-12-17 | Redesign: a landing page, a dark cinematic UI, filters pinned while scrolling, green and red ratings, a top-pick card, match percentiles and a mobile layout. |
| 2026-12-16 | Added a health check, failure alerts, the weekly catalog refresh, browser analytics and feedback on recommendations. Fixed production deploys: the Render start command still pointed at the pre-refactor layout, so every deploy since 2026-12-02 had failed while the old version kept serving. |
| 2026-12-02 | Restructured into a package (`src/series_architect`), with tests and CI |

---

## License

Copyright © 2026 Aviel Yitzhak. All rights reserved. This is proprietary software; no license is granted to use, copy, modify or distribute it.

## Attribution

This product uses the TMDB API but is not endorsed or certified by TMDB. Data and posters are provided by [The Movie Database (TMDB)](https://www.themoviedb.org/).

Award data from [Wikidata](https://www.wikidata.org/) (CC0). Genre and rating information courtesy of IMDb (https://www.imdb.com). Used with permission, under IMDb's [non-commercial datasets license](https://developer.imdb.com/non-commercial-datasets/), for personal and non-commercial use.

## Contact

Aviel Yitzhak · [GitHub](https://github.com/aviel-yitzhak) · [Project](https://github.com/aviel-yitzhak/SeriesArchitect)
