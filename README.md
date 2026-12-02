# Series Architect

A personalized TV series recommendation system based on content similarity: genres, keywords, semantic text embeddings and series metadata.

## Overview

Series Architect is a three-tier application that helps users discover TV series tailored to their unique tastes. Unlike simple genre-based recommendations, it uses a sophisticated similarity engine that analyzes multiple dimensions including genres, keywords, release years, production countries, popularity metrics, content ratings, and series length.

The system learns from user preferences (likes and dislikes) to generate personalized recommendations while intelligently filtering out series similar to those disliked.

## Key Features

- **Multi-Factor Similarity Analysis**: Combines 7 different feature dimensions with configurable weights
- **Smart Filtering**: Pre-filters catalog by language, genre, decade, and status before recommendation
- **Dislike-Based Exclusion**: Automatically excludes series similar to user dislikes
- **Anchor Series Support**: Allows marking key reference series for stronger weighting
- **Real-Time TMDB Integration**: Keeps catalog updated with latest series data
- **Dual Language Support**: Displays titles in both Hebrew and English
- **Israeli Streaming Focus**: Shows availability on Israeli streaming platforms

## Architecture

Series Architect follows a clean three-tier architecture:

```
┌─────────────────────────────────────────────────────────────┐
│                      UI Layer (Flask)                       │
│  • Web Interface                                            │
│  • User Rating Collection                                   │
│  • Recommendation Display                                   │
└─────────────────────────────────────────────────────────────┘
                            ↓
┌─────────────────────────────────────────────────────────────┐
│                   Logic Layer (Python)                      │
│  • Recommendation Engine                                    │
│  • Similarity Calculations                                  │
│  • Feature Vector Building                                  │
│  • User Profile Management                                  │
└─────────────────────────────────────────────────────────────┘
                            ↓
┌─────────────────────────────────────────────────────────────┐
│                  Data Layer (PostgreSQL)                    │
│  • TMDB API Integration                                     │
│  • ETL Processing                                           │
│  • Database Operations                                      │
│  • Catalog Management                                       │
└─────────────────────────────────────────────────────────────┘
```

### Technology Stack

**Backend:**
- Python 3.11+
- Flask 3.1.2 (Web framework)
- PostgreSQL (Database)
- psycopg2 (Database driver)

**Data Processing:**
- NumPy (Numerical operations)

**External APIs:**
- TMDB API (The Movie Database)

**Frontend:**
- HTML5/CSS3
- JavaScript (ES6+)
- Responsive design

## Project Structure

```
SeriesArchitect/
├── src/series_architect/
│   ├── config.py            # Settings from environment / .env (pydantic-settings)
│   ├── db.py                # PostgreSQL connection pool + query helpers
│   ├── logging_config.py
│   ├── etl/                 # TMDB ingestion
│   │   ├── tmdb.py          # Fetch one series from TMDB, upsert into the DB
│   │   ├── catalog.py       # CLI: expand catalog by language / refresh all
│   │   └── embeddings.py    # Offline semantic embeddings
│   ├── recommender/         # Recommendation engine
│   │   ├── service.py       # Public API: get_recommendations()
│   │   ├── similarity.py    # User profile, dislike exclusion, scoring
│   │   ├── features.py      # Per-feature similarity functions
│   │   ├── filters.py       # SQL candidate pre-filtering
│   │   └── constants.py     # Weights, thresholds, TMDB reference data
│   ├── evaluation/
│   │   └── benchmark.py     # Compare results with TMDB "similar"
│   └── web/                 # Flask app (factory + blueprint, templates, static)
├── tests/                   # pytest suite
├── .github/workflows/ci.yml # Lint + tests on every push / PR
├── pyproject.toml
└── requirements.txt         # Runtime dependencies
```

## Installation

### Prerequisites

- Python 3.11+
- PostgreSQL 15+
- A free TMDB API read access token

### Setup

```bash
git clone https://github.com/aviel-yitzhak/SeriesArchitect.git
cd SeriesArchitect
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scriptsctivate
pip install -e ".[dev]"
cp .env.example .env             # then fill in the values
```

To get a TMDB token: create an account at [themoviedb.org](https://www.themoviedb.org/),
go to Settings → API and copy the "API Read Access Token".

### Populate the catalog

```bash
series-catalog expand en --pages 5   # top 100 English-language series
series-catalog expand ko --pages 3
series-catalog repair                # refresh every series already stored
```

Optional semantic embeddings (downloads a ~470MB model):

```bash
pip install -e ".[embeddings]"
python -m series_architect.etl.embeddings
```

## Running the Application

```bash
flask --app "series_architect.web:create_app()" run --debug
```

The application will be available at `http://localhost:5000`.
In production it runs under gunicorn (see `Procfile`).

### Usage Flow

1. **Select Filters** (Optional)
   - Choose languages (English, Hebrew, Spanish, Japanese)
   - Select genres (Drama, Crime, Comedy, etc.)
   - Pick decades (2000s, 2010s, 2020s)

2. **Rate Series**
   - Browse series matching your filters
   - Like (👍) series you enjoy
   - Dislike (👎) series you don't like
   - Minimum: 5 likes, 10 total ratings

3. **Get Recommendations**
   - View personalized recommendations
   - See similarity scores
   - Check streaming availability

## How It Works

### Recommendation Algorithm

Series Architect uses a weighted feature similarity approach:

1. **Feature Similarity**: Every pair of series is compared on:
   - Semantic embedding similarity (30% weight)
   - Genre overlap (20% weight)
   - Keywords overlap (20% weight)
   - Year proximity (10% weight)
   - Origin country (8% weight)
   - Popularity level (6% weight)
   - Content rating (3% weight)
   - Number of seasons (3% weight)

2. **User Profile Building**: 
   - Aggregates liked series into a "virtual series"
   - Anchor series get 2x weight
   - Disliked series are tracked separately

3. **Similarity Calculation**:
   - Calculates weighted similarity to user profile
   - Uses Jaccard similarity for categorical features
   - Normalized distance for numerical features

4. **Dislike Exclusion**:
   - Identifies series too similar to dislikes (>0.7 threshold)
   - Removes them from candidates

5. **Ranking & Results**:
   - Sorts by similarity score
   - Returns top N recommendations
   - Enriches with metadata

### Configuration

All algorithm parameters (feature weights, minimum ratings, the dislike exclusion threshold)
live in `src/series_architect/recommender/constants.py`.

## Database Schema

The system uses 7 main tables:

**Core Tables:**
- `series` - Main series catalog
- `genres` - Genre definitions
- `keywords` - Keyword/theme definitions
- `streaming_providers` - Streaming service providers

**Relationship Tables:**
- `series_genres` - Series-to-genre mapping
- `series_keywords` - Series-to-keyword mapping
- `series_availability` - Series availability per provider/country


## Performance Optimization

- **Caching**: Series data, genres, and keywords are cached in memory
- **Batch Queries**: Database queries are optimized to fetch in batches
- **Pre-filtering**: Reduces candidate pool before expensive similarity calculations

## API Reference

### Main Recommendation Function

```python
from series_architect.recommender.service import get_recommendations

user_ratings = [
    (1396, 1, True),   # Breaking Bad - Like (Anchor)
    (60059, 1, False), # Better Call Saul - Like
    (1668, -1, False)  # Friends - Dislike
]

filters = {
    'languages': ['en'],
    'status': ['Running', 'Ended'],
    'decades': [2000, 2010, 2020],
    'genres': [18, 80]  # Drama, Crime
}

recommendations = get_recommendations(
    user_ratings=user_ratings,
    filters=filters,
    top_n=10
)
```

## Development

```bash
pytest                      # run the test suite
ruff format src tests       # format
ruff check src tests        # lint
python -m series_architect.evaluation.benchmark   # compare with TMDB "similar"
```

Set `LOG_LEVEL=DEBUG` in `.env` to see per-pair similarity scores.

## Known Limitations

1. **Single Country Focus**: Currently optimized for Israeli market (streaming providers)
2. **No User Accounts**: All ratings are session-based (no persistence across sessions)
3. **Cold Start Problem**: Requires minimum 5 likes to generate recommendations
4. **Language Limitation**: TMDB data primarily in Hebrew and English

## Future Enhancements

- **User Authentication**: Persistent user accounts and rating history
- **Collaborative Filtering**: Learn from similar users' preferences
- **Deep Learning**: Neural network-based embeddings for better similarity
- **Multi-Country Support**: Configurable streaming provider regions
- **Mobile App**: Native iOS/Android applications
- **Social Features**: Share recommendations with friends
- **Watch History Integration**: Import from streaming services

## License

Copyright © 2026 Aviel Yitzhak. All rights reserved.
This is proprietary software; no license is granted to use, copy, modify or distribute it.

## Attribution

This product uses the TMDB API but is not endorsed or certified by TMDB.

Data provided by [The Movie Database (TMDB)](https://www.themoviedb.org/).

## Contact

Aviel Yitzhak - [GitHub](https://github.com/aviel-yitzhak)

Project Link: [https://github.com/aviel-yitzhak/SeriesArchitect](https://github.com/aviel-yitzhak/SeriesArchitect)
