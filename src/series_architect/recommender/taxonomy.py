"""
Series Architect - genre taxonomy.

Two layers, modelled on IMDb:

* **Main genres** use IMDb's genre names. A series gets the IMDb genres of its
  IMDb title (up to three, from IMDb's non-commercial dataset) plus its TMDB
  genres mapped onto the same names. TMDB merges science fiction and fantasy
  into one genre; when IMDb or the sub-genres below say which it is, the
  merged genre resolves to that one.
* **Sub-genres** are our own list in the spirit of IMDb's "interests" (IMDb
  does not publish those in its datasets). They are assigned from TMDB
  keywords, and for series without matching keywords from the similarity of
  the overview embedding to each sub-genre's description (etl/genres.py).

Keyword lists were chosen from the keywords that 3+ catalog series use
(catalog audit, 2026-12-24). Broad keywords that mislabel shows, such as
"adventure", "king" or "based on comic", were left out.
"""

from __future__ import annotations

from dataclasses import dataclass

MAIN_GENRES = (
    "Action",
    "Adventure",
    "Animation",
    "Biography",
    "Comedy",
    "Crime",
    "Documentary",
    "Drama",
    "Family",
    "Fantasy",
    "Game-Show",
    "History",
    "Horror",
    "Music",
    "Musical",
    "Mystery",
    "News",
    "Reality-TV",
    "Romance",
    "Sci-Fi",
    "Sport",
    "Talk-Show",
    "Thriller",
    "War",
    "Western",
)

TMDB_SCI_FI_FANTASY = 10765

# TMDB TV genre id -> IMDb-style main genres
TMDB_TO_MAIN: dict[int, tuple[str, ...]] = {
    10759: ("Action", "Adventure"),
    16: ("Animation",),
    35: ("Comedy",),
    80: ("Crime",),
    99: ("Documentary",),
    18: ("Drama",),
    10751: ("Family",),
    10762: ("Family",),  # Kids
    9648: ("Mystery",),
    10763: ("News",),
    10764: ("Reality-TV",),
    TMDB_SCI_FI_FANTASY: ("Sci-Fi", "Fantasy"),  # resolved when possible
    10766: ("Drama", "Romance"),  # Soap
    10767: ("Talk-Show",),
    10768: ("War",),  # War & Politics; politics is a sub-genre
    37: ("Western",),
    36: ("History",),
    10749: ("Romance",),
}


@dataclass(frozen=True)
class SubGenre:
    slug: str
    name: str
    parent: str  # main genre
    keywords: frozenset[str]
    description: str  # embedded and compared with each overview


def _sg(slug, name, parent, keywords, description):
    return SubGenre(slug, name, parent, frozenset(keywords), description)


SUBGENRES: tuple[SubGenre, ...] = (
    # --- Sci-Fi
    _sg(
        "space-sci-fi",
        "Space Sci-Fi",
        "Sci-Fi",
        {
            "alien",
            "alien planet",
            "distant  planet",
            "galaxy",
            "space",
            "space adventure",
            "space exploration",
            "space opera",
            "space travel",
            "space war",
            "spacecraft",
            "spaceship",
        },
        "Science fiction in outer space: starships, alien worlds, interstellar travel and galactic wars.",
    ),
    _sg(
        "time-travel",
        "Time Travel & Alternate Worlds",
        "Sci-Fi",
        {"time travel", "time machine", "time loop", "parallel universe", "alternate history"},
        "Characters travel through time or cross into parallel universes and alternate histories.",
    ),
    _sg(
        "dystopian",
        "Dystopian & Post-Apocalyptic",
        "Sci-Fi",
        {"dystopia", "post-apocalyptic future", "apocalypse", "distant future", "future"},
        "A dark future society or the world after an apocalypse, where survivors face oppression or ruin.",
    ),
    _sg(
        "tech-sci-fi",
        "AI & Tech Sci-Fi",
        "Sci-Fi",
        {
            "artificial intelligence (a.i.)",
            "robot",
            "android",
            "cyborg",
            "cyberpunk",
            "virtual reality",
            "mad scientist",
        },
        "Artificial intelligence, robots, androids and technology that changes what it means to be human.",
    ),
    # --- Fantasy
    _sg(
        "epic-fantasy",
        "Epic Fantasy",
        "Fantasy",
        {
            "fantasy world",
            "high fantasy",
            "dragon",
            "kingdom",
            "sword and sorcery",
            "sword and sandal",
            "medieval",
        },
        "Epic fantasy in an invented medieval world of kingdoms, dragons, quests and wars for a throne.",
    ),
    _sg(
        "dark-fantasy",
        "Dark Fantasy",
        "Fantasy",
        {"dark fantasy"},
        "Grim, violent fantasy where magic and monsters bring horror and moral darkness.",
    ),
    _sg(
        "magic-witches",
        "Magic & Witches",
        "Fantasy",
        {"magic", "witch", "witchcraft", "urban fantasy", "supernatural power", "psychic power", "wizard"},
        "Witches, wizards and people with magical or psychic powers hidden in the everyday modern world.",
    ),
    _sg(
        "myth-fairy-tale",
        "Myth & Fairy Tale",
        "Fantasy",
        {"fairy tale", "mythology", "god", "enchant", "fairy"},
        "Fairy tales, myths and legends retold, with gods, curses and enchanted creatures.",
    ),
    # --- Superhero
    _sg(
        "superhero",
        "Superhero",
        "Action",
        {
            "superhero",
            "super power",
            "superhero team",
            "marvel cinematic universe (mcu)",
            "teen superhero",
            "super villain",
            "supervillain",
            "crime fighter",
            "dc comics",
        },
        "Superheroes with special powers and secret identities fight supervillains to save the city.",
    ),
    # --- Horror
    _sg(
        "supernatural-horror",
        "Supernatural Horror",
        "Horror",
        {
            "supernatural",
            "supernatural horror",
            "ghost",
            "haunted house",
            "demon",
            "possession",
            "paranormal",
            "paranormal phenomena",
            "paranormal investigation",
            "fighting supernatural",
            "exorcism",
        },
        "Ghosts, demons, possession and haunted places; investigators confront the paranormal.",
    ),
    _sg(
        "vampires-werewolves",
        "Vampires & Werewolves",
        "Horror",
        {"vampire", "werewolf"},
        "Vampires, werewolves and other supernatural creatures, often in love and at war with humans.",
    ),
    _sg(
        "psychological-horror",
        "Psychological & Gory Horror",
        "Horror",
        {"horror", "psychological horror", "macabre", "gore", "folk horror", "zombie"},
        "Terrifying horror built on dread, gore, madness, monsters or the undead.",
    ),
    # --- Crime
    _sg(
        "police-procedural",
        "Police Procedural",
        "Crime",
        {
            "police procedural",
            "police",
            "police detective",
            "police investigation",
            "procedural",
            "nypd",
            "lapd",
            "fbi",
            "fbi agent",
            "police officer",
            "homicide detective",
            "forensic science",
            "crime investigation",
            "criminal investigation",
            "police profiling",
            "criminal consultant",
            "israeli police",
        },
        "A team of police detectives or FBI agents solves a new crime case every episode.",
    ),
    _sg(
        "whodunit",
        "Whodunit & Detective",
        "Mystery",
        {
            "detective",
            "murder mystery",
            "whodunit",
            "private investigator",
            "private detective",
            "cosy crime",
            "gang solves mystery",
            "murder investigation",
        },
        "A clever detective investigates a murder and uncovers who did it among the suspects.",
    ),
    _sg(
        "organized-crime",
        "Gangsters & Cartels",
        "Crime",
        {
            "organized crime",
            "gangster",
            "drug cartel",
            "drug lord",
            "cartel",
            "mexican cartel",
            "drug dealer",
            "drug trafficking",
            "kingpin",
            "crime family",
            "israeli mafia",
            "mafia",
        },
        "Gangsters, mafia families and drug cartels fight for power, money and territory.",
    ),
    _sg(
        "legal-drama",
        "Legal Drama",
        "Drama",
        {"lawyer", "legal drama", "courtroom", "courtroom drama", "law firm", "criminal lawyer"},
        "Lawyers fight cases in court and behind the scenes at a law firm.",
    ),
    _sg(
        "serial-killer",
        "Serial Killer",
        "Crime",
        {"serial killer", "psychotic"},
        "The hunt for a serial killer, or a story told from inside a killer's mind.",
    ),
    _sg(
        "heist-con",
        "Heist & Con Artists",
        "Crime",
        {"heist", "con man", "white collar criminal"},
        "Thieves plan a heist, or con artists pull off scams and lies.",
    ),
    # --- Thriller
    _sg(
        "spy",
        "Spy & Espionage",
        "Thriller",
        {
            "espionage",
            "spy",
            "secret agent",
            "spy thriller",
            "central intelligence agency (cia)",
            "mossad",
            "undercover agent",
            "undercover",
            "national security",
            "terrorism",
        },
        "Spies, secret agents and undercover operatives on missions against terrorists and enemy states.",
    ),
    _sg(
        "psychological-thriller",
        "Psychological Thriller",
        "Thriller",
        {"psychological thriller"},
        "A tense psychological thriller of manipulation, obsession and paranoia.",
    ),
    _sg(
        "conspiracy",
        "Conspiracy & Secret Societies",
        "Thriller",
        {"conspiracy", "secret organization", "cult"},
        "Ordinary people uncover a conspiracy, a secret organization or a dangerous cult.",
    ),
    # --- Drama
    _sg(
        "medical-drama",
        "Medical Drama",
        "Drama",
        {"medical drama", "hospital", "doctor", "nurse", "medical"},
        "Doctors and nurses save lives and fall in love in a busy hospital.",
    ),
    _sg(
        "teen-drama",
        "Teen & High School",
        "Drama",
        {
            "teen drama",
            "high school",
            "teenage romance",
            "teenager",
            "teenage girl",
            "school",
            "school life",
            "private school",
            "bullying",
            "japanese high school",
        },
        "Teenagers in high school deal with friendship, first love, popularity and bullying.",
    ),
    _sg(
        "coming-of-age",
        "Coming-of-Age",
        "Drama",
        {"coming of age", "self-discovery"},
        "A young person grows up, discovers who they are and finds their place in the world.",
    ),
    _sg(
        "political-drama",
        "Political Drama",
        "Drama",
        {
            "politics",
            "political",
            "usa politics",
            "power politics",
            "political intrigue ",
            "the white house",
            "voting",
            "corruption",
        },
        "Politicians fight for power through elections, scandals, corruption and backroom deals.",
    ),
    _sg(
        "period-drama",
        "Period & Historical Drama",
        "History",
        {
            "period drama",
            "historical",
            "historical drama",
            "costume drama",
            "period piece",
            "upstairs downstairs",
        },
        "A historical period drama of costumes, class and great events from the past.",
    ),
    _sg(
        "family-drama",
        "Family Drama",
        "Drama",
        {
            "family drama",
            "dysfunctional family",
            "family conflict",
            "family relationships",
            "big family",
            "sibling relationship",
        },
        "A family drama about parents, siblings and the secrets and conflicts that bind them.",
    ),
    _sg(
        "telenovela",
        "Telenovela & Soap",
        "Romance",
        {"telenovela", "soap opera", "melodramatic", "love triangle", "infidelity"},
        "A melodramatic telenovela of forbidden love, betrayal, love triangles and family secrets.",
    ),
    _sg(
        "military",
        "Military & War",
        "War",
        {
            "military",
            "idf",
            "israeli defense force",
            "israel army",
            "soldier",
            "navy",
            "war",
            "world war ii",
            "palestinian-israeli conflict",
            "post-traumatic stress disorder (ptsd)",
        },
        "Soldiers in combat and in the army, and the scars that war leaves on them.",
    ),
    _sg(
        "religious-life",
        "Religious & Jewish Life",
        "Drama",
        {"orthodox jewish", "jewish life", "religion", "bible"},
        "Life in a religious community, like an orthodox Jewish family, torn between faith and modern life.",
    ),
    _sg(
        "true-story",
        "Based on a True Story",
        "Biography",
        {"based on true story", "biography"},
        "A dramatization of real events and real people.",
    ),
    # --- Comedy
    _sg(
        "sitcom",
        "Sitcom",
        "Comedy",
        {"sitcom", "roommates", "group of friends"},
        "A sitcom about a group of friends, roommates or neighbors and their everyday funny situations.",
    ),
    _sg(
        "workplace-comedy",
        "Workplace Comedy",
        "Comedy",
        {"workplace comedy", "workplace", "office", "employer employee relationship"},
        "A comedy about coworkers and their boss in an office or other workplace.",
    ),
    _sg(
        "dark-comedy",
        "Dark Comedy",
        "Comedy",
        {"dark comedy", "dramedy", "black comedy"},
        "A dark comedy that finds humor in death, crime, misery or taboo subjects.",
    ),
    _sg(
        "satire-parody",
        "Satire & Parody",
        "Comedy",
        {
            "satire",
            "parody",
            "political satire",
            "social satire",
            "satirical",
            "mockumentary",
            "breaking the fourth wall",
            "sketch comedy",
        },
        "Satire, parody and sketch comedy that mocks politics, society and celebrities.",
    ),
    _sg(
        "romantic-comedy",
        "Romantic Comedy",
        "Romance",
        {"romcom", "romantic comedy", "dating"},
        "A romantic comedy about dating, falling in love and funny relationship mishaps.",
    ),
    _sg(
        "love-story",
        "Love Story",
        "Romance",
        {"romance", "love story", "love", "romantic", "interspecies romance"},
        "A love story about two people falling in love against the odds.",
    ),
    # --- Animation
    _sg(
        "anime",
        "Anime",
        "Animation",
        {"anime", "based on manga", "shounen"},
        "Japanese anime based on manga, with young heroes, battles and friendship.",
    ),
    _sg(
        "adult-animation",
        "Adult Animation",
        "Animation",
        {"adult animation", "adult humor", "crude humor"},
        "An animated series for adults with crude, absurd or satirical humor.",
    ),
    _sg(
        "kids-cartoon",
        "Kids Cartoon",
        "Family",
        {"cartoon", "kids", "anthropomorphism", "3d animation"},
        "A colorful cartoon for children with talking animals, songs and simple adventures.",
    ),
    # --- Action / Adventure
    _sg(
        "martial-arts",
        "Martial Arts",
        "Action",
        {"martial arts", "ninja", "sword fight", "fighting", "tournament"},
        "Martial arts fighters, ninjas and swordsmen train and battle in tournaments.",
    ),
    _sg(
        "survival",
        "Survival",
        "Adventure",
        {"survival", "disaster"},
        "People stranded after a disaster or on an island fight to survive and escape.",
    ),
    _sg(
        "neo-western",
        "Neo-Western",
        "Western",
        {"neo-western", "outlaw", "ranch", "small town sheriff"},
        "A modern western of ranchers, outlaws and sheriffs in the wide American frontier.",
    ),
    # --- Unscripted
    _sg(
        "reality-competition",
        "Reality Competition",
        "Reality-TV",
        {"reality competition", "competition", "game show", "trivia"},
        "Contestants compete in challenges or quiz rounds to win a prize on a reality or game show.",
    ),
    _sg(
        "late-night",
        "Late-Night & Talk",
        "Talk-Show",
        {"late-night show", "talk show", "late night", "celebrity interview", "interview"},
        "A talk show where a host interviews celebrities, with monologues and comedy segments.",
    ),
    _sg(
        "sports",
        "Sports",
        "Sport",
        {"sports", "football (soccer)", "basketball"},
        "Athletes, teams and coaches on the field and behind the scenes of sport.",
    ),
)

SUBGENRE_BY_SLUG = {s.slug: s for s in SUBGENRES}
_KEYWORD_TO_SLUGS: dict[str, set[str]] = {}
for _s in SUBGENRES:
    for _k in _s.keywords:
        _KEYWORD_TO_SLUGS.setdefault(_k, set()).add(_s.slug)
ALL_SUBGENRE_KEYWORDS = frozenset(_KEYWORD_TO_SLUGS)


MAX_SUBGENRES = 3


def subgenres_from_keywords(keyword_names, limit: int | None = MAX_SUBGENRES) -> set[str]:
    """Sub-genres whose keywords the series has; the `limit` with the most matches."""
    counts: dict[str, int] = {}
    for name in keyword_names:
        if name:
            for slug in _KEYWORD_TO_SLUGS.get(name.strip().lower(), ()):
                counts[slug] = counts.get(slug, 0) + 1
    order = {s.slug: i for i, s in enumerate(SUBGENRES)}
    ranked = sorted(counts, key=lambda slug: (-counts[slug], order[slug]))
    return set(ranked[:limit] if limit else ranked)


def main_genres(tmdb_genre_ids, imdb_genres, subgenre_slugs) -> set[str]:
    """IMDb genres plus TMDB genres mapped onto IMDb names.

    IMDb's dataset keeps only three genres per title, often the first three
    alphabetically (Star Trek: Action, Adventure, Drama), so TMDB fills the
    gap. TMDB's merged Sci-Fi & Fantasy resolves to the one that IMDb or the
    series' sub-genres name, and stays both when neither says.
    """
    genres = {g for g in imdb_genres or () if g in MAIN_GENRES}
    for gid in tmdb_genre_ids or ():
        if gid != TMDB_SCI_FI_FANTASY:
            genres.update(TMDB_TO_MAIN.get(gid, ()))
    if TMDB_SCI_FI_FANTASY in set(tmdb_genre_ids or ()):
        parents = {SUBGENRE_BY_SLUG[s].parent for s in subgenre_slugs or () if s in SUBGENRE_BY_SLUG}
        genres |= ({"Sci-Fi", "Fantasy"} & (genres | parents)) or {"Sci-Fi", "Fantasy"}
    return genres


def allowed_subgenres(genres: set[str]) -> list[SubGenre]:
    """Sub-genres the embedding may assign: only under a main genre the series has."""
    return [s for s in SUBGENRES if s.parent in genres]
