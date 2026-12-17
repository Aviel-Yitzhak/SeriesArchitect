/**
 * Series Architect - Recommendations page
 */

const ICONS = {
    like: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 10v11H4V10zM7 10l4-8a3 3 0 0 1 3 3v4h5.5a2 2 0 0 1 2 2.3l-1.4 8A2 2 0 0 1 18 21H7"/></svg>',
    dislike: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17 14V3h3v11zM17 14l-4 8a3 3 0 0 1-3-3v-4H4.5a2 2 0 0 1-2-2.3l1.4-8A2 2 0 0 1 6 3h11"/></svg>'
};
const POSTER_BASE = 'https://image.tmdb.org/t/p/w500';

const state = {
    allRecommendations: [],
    feedback: {},      // { tmdb_id: 1 | -1 }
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

/** "Top 3%" style label from the match percentile (share of candidates ranked lower). */
function matchLabel(series) {
    if (typeof series.match_percentile !== 'number') return null;
    return `Top ${Math.max(1, 100 - series.match_percentile)}%`;
}

function matchSentence(series) {
    if (typeof series.match_percentile !== 'number') return 'Picked for your taste.';
    if (series.match_percentile >= 99) return 'A closer match than 99% of the series we compared with your taste.';
    return `A closer match than ${series.match_percentile}% of the series we compared with your taste.`;
}

function yearOf(series) {
    return series.first_air_date ? series.first_air_date.substring(0, 4) : null;
}

function metaLine(series) {
    return [(series.genres || []).slice(0, 2).join(' · '), yearOf(series)].filter(Boolean).join(' · ');
}

function poster(series, withBadge) {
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
    const label = withBadge && matchLabel(series);
    if (label) {
        const badge = document.createElement('span');
        badge.className = 'match-badge';
        badge.textContent = label;
        el.appendChild(badge);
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
    document.getElementById('more-title').hidden = rest.length === 0;
}

function renderTopPick(series) {
    const section = document.getElementById('top-pick');
    section.hidden = false;
    section.replaceChildren();

    const posterBtn = document.createElement('button');
    posterBtn.type = 'button';
    posterBtn.className = 'top-pick-poster';
    posterBtn.setAttribute('aria-label', `Details: ${titleOf(series)}`);
    posterBtn.appendChild(poster(series, false));
    posterBtn.addEventListener('click', () => openModal(series));

    const body = document.createElement('div');
    body.className = 'top-pick-body';

    const head = document.createElement('div');
    head.className = 'top-pick-head';
    const pill = document.createElement('span');
    pill.className = 'match-pill';
    pill.textContent = ['Top pick', matchLabel(series)].filter(Boolean).join(' · ');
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

    const note = document.createElement('p');
    note.className = 'top-pick-meta';
    note.style.margin = '0';
    note.textContent = matchSentence(series);

    const actions = document.createElement('div');
    actions.className = 'top-pick-actions';
    actions.append(
        feedbackButton(series, 0, 1, true),
        feedbackButton(series, 0, -1, true)
    );
    const details = document.createElement('button');
    details.type = 'button';
    details.className = 'btn btn-ghost';
    details.textContent = 'Details';
    details.addEventListener('click', () => openModal(series));
    actions.appendChild(details);

    body.append(head, h2, overview, note, actions);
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
    open.appendChild(poster(series, true));
    open.addEventListener('click', () => openModal(series));

    const title = document.createElement('p');
    title.className = 'card-title';
    title.textContent = titleOf(series);
    title.title = titleOf(series);

    const meta = document.createElement('p');
    meta.className = 'card-meta';
    meta.textContent = metaLine(series);

    const row = document.createElement('div');
    row.className = 'vote-row';
    row.append(feedbackButton(series, index, 1, false), feedbackButton(series, index, -1, false));

    card.append(open, title, meta, row);
    return card;
}

/** Like / dislike on a recommendation: the north-star metric. */
function feedbackButton(series, index, value, withText) {
    const kind = value === 1 ? 'like' : 'dislike';
    const text = value === 1 ? 'Good pick' : 'Not for me';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `vote ${kind}${withText ? ' vote-pill' : ''}`;
    btn.dataset.tmdbId = series.tmdb_id;
    btn.dataset.value = value;
    btn.innerHTML = ICONS[kind] + (withText ? `<span>${text}</span>` : '');
    btn.setAttribute('aria-label', withText ? text : `${text}: ${titleOf(series)}`);
    btn.addEventListener('click', (e) => {
        e.stopPropagation();
        giveFeedback(series, index, value);
    });
    paintButton(btn, state.feedback[series.tmdb_id]);
    return btn;
}

function paintButton(btn, current) {
    const on = Number(btn.dataset.value) === current;
    btn.classList.toggle('selected', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
}

function giveFeedback(series, index, value) {
    const previous = state.feedback[series.tmdb_id];
    const next = previous === value ? 0 : value;  // clicking again clears it
    if (next === 0) delete state.feedback[series.tmdb_id];
    else state.feedback[series.tmdb_id] = next;

    document.querySelectorAll(`.vote[data-tmdb-id="${series.tmdb_id}"]`).forEach(b => paintButton(b, state.feedback[series.tmdb_id]));
    const card = document.querySelector(`.rec-card[data-tmdb-id="${series.tmdb_id}"]`);
    if (card) card.classList.toggle('disliked', next === -1);

    track('recommendation_feedback', {
        tmdb_id: series.tmdb_id,
        title: series.title_en || null,
        position: index + 1,
        match_percentile: series.match_percentile ?? null,
        value: next,              // 1 like, -1 dislike, 0 cleared
        previous: previous || 0
    });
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

    const match = document.getElementById('modal-match');
    const label = matchLabel(series);
    match.hidden = !label;
    match.textContent = label || '';

    document.getElementById('modal-title').textContent = titleOf(series);

    const rating = Number(series.vote_average);
    const facts = [
        rating > 0 ? `★ ${rating.toFixed(1)} TMDB` : null,
        yearOf(series),
        [series.status, series.number_of_seasons ? `${series.number_of_seasons} seasons` : null].filter(Boolean).join(' · ') || null,
        (series.genres || []).join(' · ') || null,
        Array.isArray(series.origin_country) ? series.origin_country.join(', ') : series.origin_country
    ].filter(Boolean);
    document.getElementById('modal-facts').replaceChildren(...facts.map(f => {
        const s = document.createElement('span');
        s.className = 'fact';
        s.textContent = f;
        return s;
    }));

    document.getElementById('modal-overview').textContent = series.overview || 'No summary available yet.';
    document.getElementById('modal-match-note').textContent = matchSentence(series);
    document.getElementById('modal-actions').replaceChildren(
        feedbackButton(series, index, 1, true),
        feedbackButton(series, index, -1, true)
    );
    document.querySelectorAll('#modal-actions .vote').forEach(b => { b.style.flex = '1'; });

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
