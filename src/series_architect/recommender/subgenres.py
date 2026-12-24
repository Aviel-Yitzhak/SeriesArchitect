"""
Sub-genres for TMDB's merged "Sci-Fi & Fantasy" TV genre.

TMDB TV has a single genre for science fiction and fantasy, and none for
superheroes, so Doraemon and Game of Thrones look identical on genre. We
split that genre into four sub-genres derived from the series' TMDB keywords.
A series can have several (Loki is superhero and sci-fi). A series with the
merged genre but none of these keywords keeps the merged genre.

The sub-genres get negative ids so they never clash with TMDB genre ids.
"""

from __future__ import annotations

SCI_FI_FANTASY_GENRE_ID = 10765

SCIFI = -101
FANTASY = -102
SUPERHERO = -103
SUPERNATURAL = -104

SUBGENRE_NAMES = {SCIFI: "Sci-Fi", FANTASY: "Fantasy", SUPERHERO: "Superhero", SUPERNATURAL: "Supernatural"}

# Keyword names (lower case) as TMDB spells them. Chosen from the keyword
# frequency of the 139 "Sci-Fi & Fantasy" series in the catalog (catalog
# audit, 2026-12-24). Broad keywords such as "adventure", "monster", "sword"
# or "based on comic" were left out because they mislabel shows.
SUBGENRE_KEYWORDS: dict[int, frozenset[str]] = {
    SCIFI: frozenset(
        {
            "alien",
            "alien planet",
            "alien invasion",
            "android",
            "artificial intelligence (a.i.)",
            "clone",
            "cyberpunk",
            "cyborg",
            "distant future",
            "distant  planet",
            "dystopia",
            "future",
            "galaxy",
            "mad scientist",
            "parallel universe",
            "post-apocalyptic future",
            "robot",
            "science fiction",
            "sci-fi",
            "space",
            "space adventure",
            "space exploration",
            "space opera",
            "space travel",
            "spacecraft",
            "spaceship",
            "time loop",
            "time machine",
            "time travel",
            "virtual reality",
        }
    ),
    FANTASY: frozenset(
        {
            "dark fantasy",
            "dragon",
            "elves",
            "fairy",
            "fairy tale",
            "fantasy",
            "fantasy world",
            "high fantasy",
            "kingdom",
            "magic",
            "medieval",
            "multiple realms",
            "mythical creature",
            "mythology",
            "sorcery",
            "sword and sorcery",
            "witch",
            "witchcraft",
            "wizard",
        }
    ),
    SUPERHERO: frozenset(
        {
            "dc comics",
            "dc extended universe (dceu)",
            "marvel cinematic universe (mcu)",
            "marvel comics",
            "masked superhero",
            "super power",
            "superhero",
            "superhero team",
            "superheroine",
            "superhuman",
            "supervillain",
        }
    ),
    SUPERNATURAL: frozenset(
        {
            "angel",
            "demon",
            "exorcism",
            "folk horror",
            "ghost",
            "ghosts",
            "horror",
            "paranormal",
            "paranormal phenomena",
            "spirits",
            "supernatural",
            "supernatural horror",
            "vampire",
            "werewolf",
            "zombie",
        }
    ),
}

ALL_SUBGENRE_KEYWORDS = frozenset().union(*SUBGENRE_KEYWORDS.values())


def subgenres_from_keywords(keyword_names) -> set[int]:
    names = {n.strip().lower() for n in keyword_names if n}
    return {sub for sub, words in SUBGENRE_KEYWORDS.items() if names & words}


def expand_genres(genres: set[int], subgenres: set[int]) -> set[int]:
    """Replace the merged genre with its sub-genres when there are any."""
    if SCI_FI_FANTASY_GENRE_ID not in genres or not subgenres:
        return genres
    return (genres - {SCI_FI_FANTASY_GENRE_ID}) | subgenres
