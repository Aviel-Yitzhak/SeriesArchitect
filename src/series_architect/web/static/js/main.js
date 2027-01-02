/**
 * Series Architect - Rating page
 * Filter chips, the series grid and like / super like / dislike ratings.
 */

const ICONS = {
    like: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 10v11H4V10zM7 10l4-8a3 3 0 0 1 3 3v4h5.5a2 2 0 0 1 2 2.3l-1.4 8A2 2 0 0 1 18 21H7"/></svg>',
    super: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2.5l2.9 5.9 6.6 1-4.8 4.6 1.1 6.5L12 17.4l-5.9 3.1 1.1-6.5-4.8-4.6 6.6-1z"/></svg>',
    dislike: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17 14V3h3v11zM17 14l-4 8a3 3 0 0 1-3-3v-4H4.5a2 2 0 0 1-2-2.3l1.4-8A2 2 0 0 1 6 3h11"/></svg>'
};

const LIKES_REQUIRED = 10;

const state = {
    // Filters
    languages: new Set(),
    decades: new Set(),
    genres: new Set(),

    // Series
    allSeries: [],
    displayedSeries: [],
    ratings: {},          // { tmdb_id: 1 | -1 }
    likedOrder: [],       // tmdb_ids in the order they were liked
    likedSeriesCache: {}, // { tmdb_id: series } - survives filter changes

    // UI
    currentPage: 0,
    pageSize: 32,
    loading: false,
    searchQuery: '',
    searchTimeout: null,

    // Analytics
    thresholdReported: false
};

document.addEventListener('DOMContentLoaded', function () {
    track('rate_viewed', { referrer: document.referrer || null });
    initializeFilters();
    setupModal();
    loadInitialSeries();
    setupInfiniteScroll();
    updateProgress();
});

/* ---------- Filters ---------- */

function initializeFilters() {
    document.querySelectorAll('[data-category]').forEach(button => {
        button.setAttribute('aria-pressed', 'false');
        button.addEventListener('click', () => handleFilterClick(button));
    });

    document.getElementById('clear-all-btn').addEventListener('click', clearAllFilters);
    document.querySelectorAll('[data-clear]').forEach(btn => {
        btn.addEventListener('click', () => clearCategory(btn.dataset.clear));
    });
    setupMenus();

    const searchInput = document.getElementById('search-input');
    const clearSearchBtn = document.getElementById('clear-search');

    searchInput.addEventListener('input', handleSearch);
    searchInput.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') resetSearch();
    });
    clearSearchBtn.addEventListener('click', () => {
        resetSearch();
        searchInput.focus();
    });
}

function handleFilterClick(button) {
    const { category, value } = button.dataset;
    const on = !state[category].has(value);
    if (on) state[category].add(value);
    else state[category].delete(value);
    button.classList.toggle('selected', on);
    button.setAttribute('aria-pressed', on ? 'true' : 'false');
    applyFiltersAndReload();
}

/* Filter menus: one icon button per category, each opening a small panel. */
function setupMenus() {
    document.querySelectorAll('.menu').forEach(menu => {
        const btn = menu.querySelector('.menu-btn');
        btn.addEventListener('click', (e) => {
            e.stopPropagation();
            const open = btn.getAttribute('aria-expanded') === 'true';
            closeMenus();
            if (!open) openMenu(menu);
        });
        menu.querySelector('.menu-panel').addEventListener('click', e => e.stopPropagation());
    });
    document.addEventListener('click', closeMenus);
    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        const open = document.querySelector('.menu-btn[aria-expanded="true"]');
        closeMenus();
        if (open) open.focus();
    });
}

function openMenu(menu) {
    menu.querySelector('.menu-btn').setAttribute('aria-expanded', 'true');
    menu.querySelector('.menu-panel').hidden = false;
    track('filter_menu_opened', { menu: menu.dataset.menu });
}

function closeMenus() {
    document.querySelectorAll('.menu').forEach(menu => {
        menu.querySelector('.menu-btn').setAttribute('aria-expanded', 'false');
        menu.querySelector('.menu-panel').hidden = true;
    });
}

function updateFilterCounts() {
    ['languages', 'decades', 'genres'].forEach(category => {
        const n = state[category].size;
        const badge = document.querySelector(`[data-count="${category}"]`);
        badge.textContent = n;
        badge.hidden = n === 0;
        badge.closest('.menu-btn').classList.toggle('active', n > 0);
    });
    document.getElementById('clear-all-btn').hidden = !hasActiveFilters();
}

function clearCategory(category) {
    if (state[category].size === 0) return;
    state[category].clear();
    document.querySelectorAll(`[data-category="${category}"]`).forEach(btn => {
        btn.classList.remove('selected');
        btn.setAttribute('aria-pressed', 'false');
    });
    applyFiltersAndReload();
}

function hasActiveFilters() {
    return state.languages.size + state.decades.size + state.genres.size > 0;
}

function clearAllFilters() {
    state.languages.clear();
    state.decades.clear();
    state.genres.clear();
    document.querySelectorAll('[data-category]').forEach(btn => {
        btn.classList.remove('selected');
        btn.setAttribute('aria-pressed', 'false');
    });
    applyFiltersAndReload();
}

function applyFiltersAndReload() {
    track('filters_applied', {
        languages: [...state.languages],
        decades: [...state.decades],
        genres: [...state.genres]
    });
    updateFilterCounts();
    state.currentPage = 0;
    state.displayedSeries = [];
    loadInitialSeries();
}

function handleSearch(e) {
    state.searchQuery = e.target.value.toLowerCase().trim();
    document.getElementById('clear-search').hidden = !state.searchQuery;
    clearTimeout(state.searchTimeout);
    state.searchTimeout = setTimeout(filterDisplayedSeries, 300);
}

function resetSearch() {
    document.getElementById('search-input').value = '';
    document.getElementById('clear-search').hidden = true;
    state.searchQuery = '';
    filterDisplayedSeries();
}

/* ---------- Loading and rendering ---------- */

function showMessage(text) {
    const grid = document.getElementById('series-grid');
    const msg = document.createElement('div');
    msg.className = 'empty-state';
    msg.textContent = text;
    grid.replaceChildren(msg);
}

function loadInitialSeries() {
    if (state.loading) return;
    state.loading = true;
    showMessage('Loading series…');

    const filters = {
        languages: Array.from(state.languages),
        genres: Array.from(state.genres),
        decades: Array.from(state.decades).map(d => parseInt(d, 10))
    };

    fetch('/api/get-series', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(filters)
    })
        .then(response => response.json())
        .then(data => {
            state.allSeries = data.series || [];
            state.loading = false;
            if (state.allSeries.length === 0) {
                showMessage(data.error ? 'Something went wrong loading series. Please try again.' : 'No series match these filters. Try removing one.');
                return;
            }
            state.currentPage = 0;
            state.displayedSeries = [];
            if (state.searchQuery) filterDisplayedSeries();
            else displayNextPage();
        })
        .catch(error => {
            console.error('Error loading series:', error);
            state.loading = false;
            showMessage('Something went wrong loading series. Please try again.');
        });
}

function displayNextPage() {
    const start = state.currentPage * state.pageSize;
    const nextBatch = state.allSeries.slice(start, start + state.pageSize);
    if (nextBatch.length === 0) return;
    state.displayedSeries = state.displayedSeries.concat(nextBatch);
    state.currentPage++;
    renderSeries();
}

function filterDisplayedSeries() {
    if (!state.searchQuery) {
        state.displayedSeries = state.allSeries.slice(0, Math.max(1, state.currentPage) * state.pageSize);
        renderSeries();
        return;
    }
    state.displayedSeries = state.allSeries.filter(s => s.title.toLowerCase().includes(state.searchQuery));
    if (state.displayedSeries.length === 0) {
        showMessage(`No series found for "${state.searchQuery}"`);
        return;
    }
    renderSeries();
}

function renderSeries() {
    const grid = document.getElementById('series-grid');
    grid.replaceChildren(...state.displayedSeries.map(createSeriesCard));
}

function posterElement(src, title) {
    const poster = document.createElement('div');
    poster.className = 'poster';
    if (src) {
        const img = document.createElement('img');
        img.src = src;
        img.alt = '';
        img.loading = 'lazy';
        poster.appendChild(img);
    } else {
        const fallback = document.createElement('div');
        fallback.className = 'poster-fallback';
        fallback.textContent = title;
        poster.appendChild(fallback);
    }
    return poster;
}

function createSeriesCard(series) {
    const card = document.createElement('div');
    card.className = 'series-card';
    card.dataset.tmdbId = series.tmdb_id;

    const title = document.createElement('p');
    title.className = 'card-title';
    title.textContent = series.title;
    title.title = series.title;  // full name when it is cut to two lines

    const row = document.createElement('div');
    row.className = 'vote-row';
    row.appendChild(voteButton('like', `Like ${series.title}`, () => rateSeries(series.tmdb_id, LIKE)));
    row.appendChild(
        voteButton('super', `Super like: one of my favourites (${series.title})`, () => rateSeries(series.tmdb_id, SUPER))
    );
    row.appendChild(voteButton('dislike', `Dislike ${series.title}`, () => rateSeries(series.tmdb_id, DISLIKE)));

    const open = document.createElement('button');
    open.type = 'button';
    open.className = 'poster-btn';
    open.setAttribute('aria-label', `About ${series.title}`);
    open.appendChild(posterElement(series.poster, series.title));
    open.addEventListener('click', () => openDetails(series));

    card.append(open, title, row);
    paintCard(card, state.ratings[series.tmdb_id]);
    return card;
}

function voteButton(kind, label, onClick) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `vote ${kind}`;
    btn.innerHTML = ICONS[kind];
    btn.setAttribute('aria-label', label);
    btn.setAttribute('aria-pressed', 'false');
    btn.addEventListener('click', onClick);
    return btn;
}

// Ratings: 1 like, 2 super like (a favourite, counts 3x in the picks), -1 dislike.
const LIKE = 1;
const SUPER = 2;
const DISLIKE = -1;
const VOTE_VALUES = { like: LIKE, super: SUPER, dislike: DISLIKE };

function isLike(rating) {
    return rating === LIKE || rating === SUPER;
}

function paintVotes(buttons, rating) {
    buttons.forEach(btn => {
        const kind = Object.keys(VOTE_VALUES).find(k => btn.classList.contains(k));
        const on = VOTE_VALUES[kind] === rating;
        btn.classList.toggle('selected', on);
        btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
}

function paintCard(card, rating) {
    card.classList.toggle('liked', isLike(rating));
    card.classList.toggle('super-liked', rating === SUPER);
    card.classList.toggle('disliked', rating === DISLIKE);
    paintVotes(card.querySelectorAll('.vote'), rating);
}

/* ---------- Ratings ---------- */

function rateSeries(tmdbId, rating) {
    if (state.ratings[tmdbId] === rating) {
        delete state.ratings[tmdbId];
        state.likedOrder = state.likedOrder.filter(id => id !== tmdbId);
        delete state.likedSeriesCache[tmdbId];
    } else {
        state.ratings[tmdbId] = rating;
        if (isLike(rating)) {
            if (!state.likedOrder.includes(tmdbId)) state.likedOrder.push(tmdbId);
            const series = state.allSeries.find(s => s.tmdb_id === tmdbId);
            if (series) state.likedSeriesCache[tmdbId] = series;
        } else {
            state.likedOrder = state.likedOrder.filter(id => id !== tmdbId);
            delete state.likedSeriesCache[tmdbId];
        }
    }

    const card = document.querySelector(`.series-card[data-tmdb-id="${tmdbId}"]`);
    if (card) paintCard(card, state.ratings[tmdbId]);
    paintModalButtons(tmdbId);

    const likes = likesCount();
    track('series_rated', {
        tmdb_id: tmdbId,
        rating: state.ratings[tmdbId] === undefined ? 0 : rating,  // 0 = rating removed
        likes_count: likes,
        ratings_count: Object.keys(state.ratings).length
    });

    updateProgress();
    updateThumbnails();
}

// A super like is also a like: it counts toward the 10 needed.
function likesCount() {
    return Object.values(state.ratings).filter(isLike).length;
}

function updateProgress() {
    const likes = likesCount();
    const left = Math.max(0, LIKES_REQUIRED - likes);
    document.getElementById('likes-count').textContent = likes;
    document.getElementById('likes-left').textContent = left === 0 ? 'ready' : `${left} to go`;
    document.getElementById('progress-fill').style.width = `${Math.min(100, likes * 100 / LIKES_REQUIRED)}%`;
    document.getElementById('progress').setAttribute('aria-valuenow', String(Math.min(likes, LIKES_REQUIRED)));

    const continueBtn = document.getElementById('continue-btn');
    if (likes >= LIKES_REQUIRED) {
        if (!state.thresholdReported) {
            state.thresholdReported = true;
            track('rating_threshold_reached', {
                likes_count: likes,
                ratings_count: Object.keys(state.ratings).length
            });
        }
        continueBtn.disabled = false;
        continueBtn.onclick = goToRecommendations;
    } else {
        continueBtn.disabled = true;
        continueBtn.onclick = null;
    }
}

function updateThumbnails() {
    const container = document.getElementById('liked-thumbnails');
    const thumbs = state.likedOrder
        .map(id => state.likedSeriesCache[id])
        .filter(Boolean)
        .map(series => {
            const thumb = document.createElement('div');
            thumb.className = state.ratings[series.tmdb_id] === SUPER ? 'thumb super' : 'thumb';
            if (series.poster) {
                const img = document.createElement('img');
                img.src = series.poster;
                img.alt = '';
                thumb.appendChild(img);
            }
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.textContent = '×';
            remove.setAttribute('aria-label', `Remove like: ${series.title}`);
            // Same rating again = remove it (works for a like and a super like)
            remove.addEventListener('click', () => rateSeries(series.tmdb_id, state.ratings[series.tmdb_id]));
            thumb.appendChild(remove);
            return thumb;
        });
    container.replaceChildren(...thumbs);
    container.scrollLeft = container.scrollWidth;
}

function goToRecommendations() {
    const btn = document.getElementById('continue-btn');
    btn.disabled = true;
    btn.textContent = 'Finding your picks…';
    fetch('/api/save-ratings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ratings: state.ratings })
    })
        .then(() => { window.location.href = '/picks'; })
        .catch(error => {
            console.error('Error saving ratings:', error);
            btn.disabled = false;
            btn.textContent = 'See recommendations';
        });
}

/* ---------- Details window ---------- */

const detailsCache = {};
let modalTmdbId = null;
let lastFocus = null;

function setupModal() {
    const modal = document.getElementById('series-modal');
    modal.querySelector('.modal-overlay').addEventListener('click', closeDetails);
    modal.querySelector('.modal-close').addEventListener('click', closeDetails);
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && modal.classList.contains('active')) closeDetails();
    });
}

function openDetails(series) {
    track('series_details_opened', { tmdb_id: series.tmdb_id, page: 'rate' });
    modalTmdbId = series.tmdb_id;
    lastFocus = document.activeElement;

    const img = document.getElementById('modal-poster-img');
    img.src = series.poster || '';
    img.alt = series.poster ? `Poster: ${series.title}` : '';
    img.hidden = !series.poster;
    document.getElementById('modal-title').textContent = series.title;
    document.getElementById('modal-facts').replaceChildren();
    document.getElementById('modal-overview').textContent = 'Loading…';

    const actions = document.getElementById('modal-actions');
    actions.replaceChildren(
        modalVote('like', 'Liked it', () => rateSeries(series.tmdb_id, LIKE)),
        modalVote('super', 'A favourite', () => rateSeries(series.tmdb_id, SUPER)),
        modalVote('dislike', 'Not for me', () => rateSeries(series.tmdb_id, DISLIKE))
    );
    paintModalButtons(series.tmdb_id);

    const modal = document.getElementById('series-modal');
    modal.classList.add('active');
    modal.setAttribute('aria-hidden', 'false');
    document.body.style.overflow = 'hidden';
    modal.querySelector('.modal-close').focus();

    const fill = (d) => { if (modalTmdbId === series.tmdb_id) fillDetails(d); };
    if (detailsCache[series.tmdb_id]) {
        fill(detailsCache[series.tmdb_id]);
        return;
    }
    fetch(`/api/series/${series.tmdb_id}`)
        .then(r => r.json())
        .then(data => {
            if (!data.series) throw new Error(data.error || 'No details');
            detailsCache[series.tmdb_id] = data.series;
            fill(data.series);
        })
        .catch(() => {
            if (modalTmdbId === series.tmdb_id) {
                document.getElementById('modal-overview').textContent = 'Details are not available right now.';
            }
        });
}

function fillDetails(d) {
    const rating = Number(d.vote_average);
    const facts = [
        rating > 0 ? `★ ${rating.toFixed(1)} TMDB` : null,
        d.first_air_date ? d.first_air_date.substring(0, 4) : null,
        [d.status, d.number_of_seasons ? `${d.number_of_seasons} seasons` : null].filter(Boolean).join(' · ') || null,
        (d.genres || []).join(' · ') || null,
        (d.subgenres || []).join(' · ') || null,
        Array.isArray(d.origin_country) ? d.origin_country.join(', ') : d.origin_country
    ].filter(Boolean);
    document.getElementById('modal-facts').replaceChildren(...facts.map(f => {
        const s = document.createElement('span');
        s.className = 'fact';
        s.textContent = f;
        return s;
    }));
    document.getElementById('modal-overview').textContent = d.overview || 'No summary available yet.';
}

function modalVote(kind, text, onClick) {
    const btn = voteButton(kind, text, onClick);
    btn.classList.add('vote-pill');
    btn.style.flex = '1';
    btn.insertAdjacentHTML('beforeend', `<span>${text}</span>`);
    return btn;
}

function paintModalButtons(tmdbId) {
    if (tmdbId !== modalTmdbId) return;
    paintVotes(document.querySelectorAll('#modal-actions .vote'), state.ratings[tmdbId]);
}

function closeDetails() {
    const modal = document.getElementById('series-modal');
    modal.classList.remove('active');
    modal.setAttribute('aria-hidden', 'true');
    document.body.style.overflow = '';
    modalTmdbId = null;
    if (lastFocus) lastFocus.focus();
}

/* ---------- Infinite scroll ---------- */

function setupInfiniteScroll() {
    window.addEventListener('scroll', () => {
        if (state.loading || state.searchQuery) return;
        const { scrollHeight, scrollTop, clientHeight } = document.documentElement;
        if (scrollTop + clientHeight >= scrollHeight - 400) displayNextPage();
    }, { passive: true });
}
