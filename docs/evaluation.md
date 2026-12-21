# Offline evaluation

A repeatable way to measure the recommendation engine before and after every change.
Rule: **measure first, change second, measure again** - and never edit a fixed profile to make a number look better.

## How it works

- `src/series_architect/evaluation/profiles.json` holds 12 fixed user profiles (likes, dislikes) plus
  hand-picked ground truth for each: `relevant` (held-out series this person should be shown) and `avoid`
  (series they must not be shown). Ground truth was chosen from genre/audience knowledge *before* looking at
  engine output.
- The harness calls the public engine API, `service.get_recommendations`, exactly like the web route does:
  no filters, no anchors, full catalog. The feature cache is cleared before each call so runs are independent.
- It scores the engine's **full ranking**, so it also sees items just below the visible list.
- Runs are deterministic (verified: two runs on the same data give identical rankings and metrics).

## Running

```powershell
# 1. A local catalog to evaluate on (once; rebuilds from a pg_dump, localhost only, no password)
.\scripts\setup_eval_db.ps1 -Dump ..\SeriesArchitect_archive\full_backu.sql

# 2. Point the app at it (environment variables override .env)
$env:DB_HOST="localhost"; $env:DB_PORT="5440"; $env:DB_USER="postgres"; $env:DB_PASS=""

# 3. Run, then compare against the baseline
series-eval run --label my-change
series-eval compare evaluation_results\2026-12-17-baseline.json evaluation_results\<date>-my-change.json
```

`series-eval run --no-loo` is about 8x faster (skips leave-one-out). `--only sitcom kids` runs a subset.
`series-eval validate` checks `profiles.json` without a database (also covered by the test suite).

Each run writes `evaluation_results/<date>-<label>.json` (machine-readable, used by `compare`) and a `.md`
report. The JSON records the git commit, all engine constants, and a catalog fingerprint (size, id hash,
feature coverage), and `compare` warns when two runs were made on different catalogs or profile versions.

## Metrics

k = 15, the number of picks the UI shows.

| metric | meaning | better |
|---|---|---|
| `recall@k` | share of the profile's `relevant` series that made the top k | higher |
| `ndcg@k` | like recall, but rewards relevant series ranked higher | higher |
| `mrr` | 1 / rank of the first relevant series | higher |
| `avoid@k` | share of the top k taken by `avoid` series | lower |
| `loo_hit@k`, `loo_hit@50` | leave-one-out: hide one like, is it back in the top k / 50? (no hand labels needed) | higher |
| `genre_match@k` | share of top k sharing a genre that appears in at least 40% of the likes | higher (but 1.0 everywhere can mean "genre-only") |
| `language_match@k` | share of top k in the profile's main language | higher |
| `diversity@k` | mean pairwise genre dissimilarity inside the top k (0 = identical genre sets) | descriptive |
| `popularity_pct@k` | mean catalog popularity percentile of the top k | descriptive |
| `excluded_by_dislikes` | candidates removed by the dislike-similarity rule | descriptive |
| `catalog_coverage@k` | distinct series shown across all profiles / catalog size | descriptive |

The report also lists, per feature, the mean weighted contribution to the scores of the top-k items, which
shows which features actually drive the ranking.

## Baseline - 2026-12-17

Engine as of `main` at commit `bff56fe`, catalog = the September 2026 dump (775 series: 404 en, 291 he, 60 es, 20 ja).
The local `.env` points to an old Supabase project that no longer responds, so this run used the dump of the
real catalog (same 775 series as production). The dump has no embeddings; production may. That does not change
finding 1 below (the engine never loads embeddings), but re-run on the production DB once access is set up.
Full report:
[`evaluation_results/2026-12-17-baseline.md`](../evaluation_results/2026-12-17-baseline.md).

| mean over 12 profiles | value |
|---|---|
| recall@15 | 0.479 |
| nDCG@15 | 0.429 |
| MRR | 0.573 |
| avoid@15 | 0.000 |
| leave-one-out hit@15 / hit@50 | 0.560 / 0.810 |
| language match@15 | 0.872 |
| diversity@15 | 0.181 |
| catalog coverage@15 | 0.186 (144 of 775) |
| latency | ~0.3-0.5 s per request |

Best: `anime` (recall 0.83), `sitcom` (0.78), `kids` (0.75), `prestige_crime` (0.71).
Worst: `epic_fantasy`, `spanish_narco` and `eclectic_prestige` (0.14 each), `israeli_drama` (0.25).

### What the numbers say

1. **Half the weight does nothing.** The embedding feature (weight 0.30) contributes exactly 0: the catalog
   has no embeddings, and even with them `features.preload_series_data` never loads the `embedding` column,
   so production scores it 0 for every pair. Keywords (weight 0.20) contribute 0.006 on average: their Jaccard
   is computed on an arbitrary 10-keyword subset (`list(set)[:10]`), and 29% of the catalog has no keywords
   at all (Spanish 0%, Hebrew 46% covered).
2. **The engine is a genre matcher.** Genres are the largest share of the score (0.146 of ~0.35), `genre_match@k` is 1.0 for every
   profile and diversity is 0 for six of them. Series sharing a genre combination are indistinguishable:
   `epic_fantasy` gets superhero shows (Supergirl, Titans), and the Israeli drama profile ranks Shababnikim
   above Hostages and The Gordin Cell.
3. **Dislikes have no effect.** `excluded_by_dislikes` is 0 for every profile: the exclusion threshold (0.7)
   is above any similarity the engine produces (top scores are 0.30-0.44). Dislikes only remove the disliked
   series itself.
4. **Scores are compressed.** The standard deviation of the top-50 scores is 0.007-0.049, so small feature
   noise reorders the list.
5. **Language is not a feature.** `spanish_narco` gets 14 English crime shows out of 15
   (`language_match` 0.07); `origin_country` is an exact string match (MX vs CO vs ES never match).
6. **Averaging all likes breaks broad tastes.** `eclectic_prestige` (likes across five genres) gets a generic
   "mystery/fantasy" average: leave-one-out hit@50 = 0.
7. **Kids vs adult animation leaks both ways.** `adult_animation` gets Adventure Time, Dexter's Laboratory,
   Teen Titans Go! and Phineas and Ferb in the top 10; `kids` gets Bob's Burgers and Robot Chicken in the top 15.
   Not flagged by `avoid@k` because those exact titles are not in the avoid lists.

### Known limits of the evaluation itself

- `avoid@k` is 0 everywhere: the avoid lists catch gross errors (talk shows for a crime fan) but not subtle
  ones. Tougher avoid sets should go into a profiles version 2, chosen independently of engine output.
- Ground truth is one person's judgement over a 775-series catalog; treat differences under ~0.05 in the
  means as noise.
- The catalog has no embeddings, so this run cannot measure an embedding fix. That needs a catalog with
  embeddings (milestone 2/3), and the baseline must be re-run on that catalog before comparing.
