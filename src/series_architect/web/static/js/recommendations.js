/**
 * Series Architect - Recommendations page
 */

const POSTER_BASE = 'https://image.tmdb.org/t/p/w500';

const state = {
    allRecommendations: [],
    modalSeries: null,
    lastFocus: null
};

document.addEventListener('DOMContentLoaded', function () {
    setupModal();
    loadRecommendations();
});

/* ---------- Helpers ---------- */

function titleOf(series) {
    return series.title_en || series.title_he || 'Untitled';
}

function yearOf(series) {
    return series.first_air_date ? series.first_air_date.substring(0, 4) : null;
}

// One sub-genre (the most specific label) and one main genre, then the year.
function metaLine(series) {
    const labels = [...(series.subgenres || []).slice(0, 1), ...(series.genres || [])].slice(0, 2);
    return [labels.join(' · '), yearOf(series)].filter(Boolean).join(' · ');
}

// Prestigious award wins from Wikidata, e.g. "Emmy winner · Golden Globe winner".
// No counts: Wikidata's award lists are incomplete (Game of Thrones shows 5
// Emmys of its 59), so a number would understate; "winner" is always true.
// Same order as MAJOR_AWARDS in etl/quality.py (jsonb does not keep key order).
const AWARD_ORDER = ['Emmy', 'Golden Globe', 'BAFTA', 'International Emmy', 'Peabody', 'Israeli TV Academy'];

function awardsText(series) {
    const rank = (name) => (AWARD_ORDER.includes(name) ? AWARD_ORDER.indexOf(name) : 99);
    return Object.keys(series.awards || {})
        .sort((a, b) => rank(a) - rank(b))
        .map((name) => `${name} winner`)
        .join(' · ');
}

function awardBadge(series) {
    const text = awardsText(series);
    if (!text) return null;
    const badge = document.createElement('span');
    badge.className = 'award-badge';
    badge.textContent = '\u{1F3C6}';
    badge.title = text;
    badge.setAttribute('aria-label', `Award winner: ${text}`);
    return badge;
}

function awardLine(series) {
    const text = awardsText(series);
    if (!text) return null;
    const line = document.createElement('p');
    line.className = 'award-line';
    line.textContent = `\u{1F3C6} ${text}`;
    return line;
}

function poster(series) {
    const el = document.createElement('div');
    el.className = 'poster';
    if (series.poster_path) {
        const img = document.createElement('img');
        img.src = POSTER_BASE + series.poster_path;
        img.alt = '';
        img.loading = 'lazy';
        el.appendChild(img);
    } else {
        const fallback = document.createElement('div');
        fallback.className = 'poster-fallback';
        fallback.textContent = titleOf(series);
        el.appendChild(fallback);
    }
    return el;
}

function showStatus(text) {
    const status = document.getElementById('status');
    status.hidden = false;
    status.replaceChildren();
    const p = document.createElement('p');
    p.style.margin = '0 0 20px';
    p.textContent = text;
    const back = document.createElement('a');
    back.href = '/rate';
    back.className = 'btn btn-primary';
    back.textContent = 'Back to rating';
    status.append(p, back);
}

/* ---------- Loading ---------- */

function loadRecommendations() {
    fetch('/api/get-recommendations', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({})  // ratings are already in the Flask session
    })
        .then(response => response.json())
        .then(data => {
            const recs = data.recommendations || [];
            if (data.error || recs.length === 0) {
                showStatus(data.error === 'No ratings found in session'
                    ? 'Rate a few shows first, then we can pick for you.'
                    : 'We could not find picks this time. Try rating a few more shows.');
                return;
            }
            state.allRecommendations = recs;
            track('recommendations_viewed', { count: recs.length });
            document.getElementById('status').hidden = true;
            render();
        })
        .catch(error => {
            console.error('Error loading recommendations:', error);
            showStatus('Something went wrong loading your picks. Please try again.');
        });
}

/* ---------- Rendering ---------- */

function render() {
    const [top, ...rest] = state.allRecommendations;
    renderTopPick(top);

    const grid = document.getElementById('recommendations-grid');
    grid.replaceChildren(...rest.map((series, i) => createCard(series, i + 1)));
}

function renderTopPick(series) {
    const section = document.getElementById('top-pick');
    document.getElementById('recs-layout').hidden = false;
    section.replaceChildren();

    const posterBtn = document.createElement('button');
    posterBtn.type = 'button';
    posterBtn.className = 'top-pick-poster';
    posterBtn.setAttribute('aria-label', `Details: ${titleOf(series)}`);
    posterBtn.appendChild(poster(series));
    const topBadge = awardBadge(series);
    if (topBadge) posterBtn.appendChild(topBadge);
    posterBtn.addEventListener('click', () => openModal(series));

    const body = document.createElement('div');
    body.className = 'top-pick-body';

    const head = document.createElement('div');
    head.className = 'top-pick-head';
    const pill = document.createElement('span');
    pill.className = 'match-pill';
    pill.textContent = 'Top pick';
    const meta = document.createElement('span');
    meta.className = 'top-pick-meta';
    meta.textContent = [metaLine(series), series.number_of_seasons ? `${series.number_of_seasons} seasons` : null].filter(Boolean).join(' · ');
    head.append(pill, meta);

    const h2 = document.createElement('h2');
    h2.textContent = titleOf(series);

    const overview = document.createElement('p');
    overview.className = 'top-pick-overview';
    overview.dir = 'auto';  // summaries can be Hebrew
    overview.textContent = series.overview || '';

    const actions = document.createElement('div');
    actions.className = 'top-pick-actions';
    const details = document.createElement('button');
    details.type = 'button';
    details.className = 'btn btn-ghost';
    details.textContent = 'Details';
    details.addEventListener('click', () => openModal(series));
    actions.appendChild(details);

    body.append(...[head, h2, awardLine(series), overview, actions].filter(Boolean));
    section.append(posterBtn, body);
}

function createCard(series, index) {
    const card = document.createElement('div');
    card.className = 'rec-card';
    card.dataset.tmdbId = series.tmdb_id;

    const open = document.createElement('button');
    open.type = 'button';
    open.className = 'poster-btn';
    open.setAttribute('aria-label', `Details: ${titleOf(series)}`);
    open.appendChild(poster(series));
    const badge = awardBadge(series);
    if (badge) open.appendChild(badge);
    open.addEventListener('click', () => openModal(series));

    const title = document.createElement('p');
    title.className = 'card-title';
    title.textContent = titleOf(series);
    title.title = titleOf(series);

    const meta = document.createElement('p');
    meta.className = 'card-meta';
    meta.textContent = metaLine(series);
    meta.title = metaLine(series);

    card.append(open, title, meta);
    return card;
}

/* ---------- Modal ---------- */

function setupModal() {
    const modal = document.getElementById('series-modal');
    modal.querySelector('.modal-overlay').addEventListener('click', closeModal);
    modal.querySelector('.modal-close').addEventListener('click', closeModal);
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && modal.classList.contains('active')) closeModal();
    });
}

function openModal(series) {
    const index = state.allRecommendations.indexOf(series);
    track('recommendation_opened', { tmdb_id: series.tmdb_id, position: index + 1 });
    state.modalSeries = series;
    state.lastFocus = document.activeElement;

    const img = document.getElementById('modal-poster-img');
    img.src = series.poster_path ? POSTER_BASE + series.poster_path : '';
    img.alt = series.poster_path ? `Poster: ${titleOf(series)}` : '';
    img.hidden = !series.poster_path;

    document.getElementById('modal-title').textContent = titleOf(series);

    const rating = Number(series.vote_average);
    const facts = [
        rating > 0 ? `★ ${rating.toFixed(1)} TMDB` : null,
        yearOf(series),
        [series.status, series.number_of_seasons ? `${series.number_of_seasons} seasons` : null].filter(Boolean).join(' · ') || null,
        (series.genres || []).join(' · ') || null,
        (series.subgenres || []).join(' · ') || null,
        Array.isArray(series.origin_country) ? series.origin_country.join(', ') : series.origin_country
    ].filter(Boolean);
    document.getElementById('modal-facts').replaceChildren(...facts.map(f => {
        const s = document.createElement('span');
        s.className = 'fact';
        s.textContent = f;
        return s;
    }));

    document.getElementById('modal-overview').textContent = series.overview || 'No summary available yet.';
    const awardsEl = document.getElementById('modal-awards');
    const awards = awardsText(series);
    awardsEl.textContent = awards ? `\u{1F3C6} ${awards}` : '';
    awardsEl.hidden = !awards;

    const modal = document.getElementById('series-modal');
    modal.classList.add('active');
    modal.setAttribute('aria-hidden', 'false');
    document.body.style.overflow = 'hidden';
    modal.querySelector('.modal-close').focus();
}

function closeModal() {
    const modal = document.getElementById('series-modal');
    modal.classList.remove('active');
    modal.setAttribute('aria-hidden', 'true');
    document.body.style.overflow = '';
    if (state.lastFocus) state.lastFocus.focus();
}
