// The player page. `songs` is filled in by podcasts.html
const SAVE_INTERVAL = 10;  // seconds of playback between saves
const SKIP_SECONDS = 30;
const SPEED_KEY = 'yapm-speed';
const HIDE_PLAYED_KEY = 'yapm-hide-played';
const PLAY_ICON = 'M8 5v14l11-7z';
const PAUSE_ICON = 'M6 5h4v14H6zM14 5h4v14h-4z';

const byId = (id) => document.getElementById(id);
const pageOptions = new URLSearchParams(window.location.search);
const episodes = songs.sort((a, b) => new Date(b.date) - new Date(a.date));

// One audio element is reused for every episode. Phones only let a page keep
// playing on its own if it is the same element the user started
const audio = new Audio();
audio.preload = 'metadata';

let rows = [];
let podcast = pageOptions.get('podcast') || '';  // empty shows every podcast
let seeking = false;        // the progress bar is being dragged
let current = -1;           // index in episodes
let chapters = [];
let ready = false;          // the episode is loaded and at its saved position
let playWhenReady = false;
let lastSaved = null;       // whole seconds, as stored in the database
let pendingSave = Promise.resolve();

// Server //

// Go back to the login page if the session has ended
async function apiFetch(url, options) {
  const response = await fetch(url, options);
  if (response.status === 401) {
    window.location.href = '/login';
  }
  if (!response.ok) {
    throw new Error(`${url} returned ${response.status}`);
  }
  return response;
}

// keepalive lets the request finish even if the page is being closed
function post(url, data) {
  return apiFetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
    keepalive: true
  }).catch(console.error);
}

function savePosition() {
  // A finished episode starts from the beginning if it is ever played again
  const seconds = audio.ended ? 0 : audio.currentTime;
  // Before ready, the position is still 0 and would overwrite the real one
  if (!ready || Math.floor(seconds) === lastSaved) return;
  lastSaved = Math.floor(seconds);
  pendingSave = post('/current-time', { episode_id: episodes[current].id, current_time: seconds });
}

async function fetchPosition(id) {
  await pendingSave;
  const response = await apiFetch(`/current-time?episode_id=${id}`);
  return (await response.json()).current_time_get || 0;
}

// An episode without working chapters should still play
async function fetchChapters(id) {
  try {
    const response = await apiFetch(`/episode-metadata?query=chapters&episode_id=${id}`);
    const found = (await response.json()).episode_chapters || [];
    // The server's way of saying there are none
    return found.length === 1 && found[0].title === 'No Chapters' ? [] : found;
  } catch (error) {
    console.error(error);
    return [];
  }
}

// Loading and playing //

function metadataLoaded() {
  return new Promise((resolve, reject) => {
    audio.addEventListener('loadedmetadata', resolve, { once: true });
    audio.addEventListener('error', () => reject(audio.error), { once: true });
  });
}

async function loadEpisode(index, autoplay) {
  savePosition();
  ready = false;
  playWhenReady = autoplay;
  current = index;
  chapters = [];
  lastSaved = null;
  const episode = episodes[index];
  showEpisode(episode);

  // Load before waiting for anything, while the browser still counts this as a click
  const loaded = metadataLoaded();
  audio.src = episode.url;
  audio.load();
  try {
    const [position, episodeChapters] = await Promise.all([fetchPosition(episode.id), fetchChapters(episode.id), loaded]);
    // Another episode was picked in the meantime
    if (current !== index) return;
    chapters = episodeChapters;
    // Start over if it was already at the end
    const start = position < audio.duration - 2 ? position : 0;
    lastSaved = position;
    audio.currentTime = start;
    ready = true;
    showChapters();
    showProgress();
    showLockScreenPosition();
    if (playWhenReady) play();
  } catch (error) {
    if (current !== index) return;
    console.error(error);
    byId('chapter-name').textContent = 'Could not load this episode';
  }
}

function play() {
  playWhenReady = true;
  // Browsers refuse to play until the user has clicked something
  if (ready) audio.play().catch(console.error);
}

function pause() {
  playWhenReady = false;
  audio.pause();
}

function togglePlay() {
  if (ready ? audio.paused : !playWhenReady) {
    play();
  } else {
    pause();
  }
}

function seekTo(seconds) {
  if (!ready) return;
  audio.currentTime = Math.min(Math.max(seconds, 0), audio.duration);
}

// The closest episode in that direction that is not hidden, or -1
function findEpisode(start, direction) {
  for (let i = start; i >= 0 && i < episodes.length; i += direction) {
    if (!rows[i].hidden) return i;
  }
  return -1;
}

function playNext() {
  let next = findEpisode(current + 1, 1);
  if (next === -1) next = findEpisode(0, 1);
  if (next !== -1) loadEpisode(next, true);
}

function playPrevious() {
  let previous = findEpisode(current - 1, -1);
  if (previous === -1) previous = findEpisode(episodes.length - 1, -1);
  if (previous !== -1) loadEpisode(previous, true);
}

function episodeEnded() {
  const episode = episodes[current];
  savePosition();
  post('/episode-played', { episode_id: episode.id });
  episode.played = 1;
  playWhenReady = false;
  showRows();
  const next = findEpisode(current + 1, 1);
  if (next !== -1) loadEpisode(next, true);
}

// Chapters //

function currentChapter() {
  return chapters.findLastIndex((chapter) => audio.currentTime >= chapter.startTime);
}

function skipToChapter(index) {
  if (!ready) return;
  seekTo(chapters[index].startTime);
  play();
}

function showChapters() {
  byId('no-chapters').hidden = chapters.length > 0;
  byId('chapter-list').replaceChildren(...chapters.map((chapter, index) => {
    const button = document.createElement('button');
    button.className = 'chapter';
    const time = document.createElement('span');
    time.className = 'chapter-time';
    time.textContent = formatTime(chapter.startTime);
    const title = document.createElement('span');
    title.textContent = chapter.title;
    button.append(time, title);
    button.addEventListener('click', () => skipToChapter(index));
    return button;
  }));
}

// Display //

function formatTime(seconds) {
  const total = Math.floor(seconds) || 0;
  const pad = (number) => String(number).padStart(2, '0');
  return `${Math.floor(total / 3600)}:${pad(Math.floor(total / 60) % 60)}:${pad(total % 60)}`;
}

function showProgress() {
  const bar = byId('progress-bar');
  // While dragging, the bar and the time follow the finger instead
  if (!seeking) {
    bar.max = Math.floor(audio.duration) || 1;
    bar.value = Math.floor(audio.currentTime);
    byId('current-time').textContent = formatTime(audio.currentTime);
  }
  byId('total-time').textContent = formatTime(audio.duration);
  if (!ready) return;
  const index = currentChapter();
  const name = index === -1 ? '' : `· ${chapters[index].title}`;
  if (byId('chapter-name').textContent === name) return;
  byId('chapter-name').textContent = name;
  [...byId('chapter-list').children].forEach((button, i) => {
    if (i === index) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  });
}

function showPlaying() {
  byId('play-icon').setAttribute('d', audio.paused ? PLAY_ICON : PAUSE_ICON);
  byId('toggle-play').setAttribute('aria-label', audio.paused ? 'Play' : 'Pause');
  showRows();
}

// Without this, a lock screen can keep showing where the last episode was
function showLockScreenPosition() {
  if (!ready || !('mediaSession' in navigator) || !navigator.mediaSession.setPositionState) return;
  if (!Number.isFinite(audio.duration)) return;
  navigator.mediaSession.setPositionState({
    duration: audio.duration,
    playbackRate: audio.playbackRate,
    position: Math.min(audio.currentTime, audio.duration)
  });
}

function episodeDetails(episode) {
  const details = [episode.artist, episode.date_text];
  if (episode.length) details.push(`${Math.max(Math.round(episode.length / 60), 1)} min`);
  return details.join(' · ');
}

function showEpisode(episode) {
  byId('player-bar').hidden = false;
  byId('song-title').textContent = episode.name;
  byId('bar-title').textContent = episode.name;
  byId('song-meta').textContent = episodeDetails(episode);
  byId('song-image').src = episode.cover_art_url;
  byId('bar-image').src = episode.cover_art_url;
  // The server has already removed anything unsafe from this
  byId('description-full-text').innerHTML = episode.description;
  byId('chapter-name').textContent = '';
  showChapters();
  document.title = `${episode.artist} - ${episode.name}`;
  showRows();
  if ('mediaSession' in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: episode.name,
      artist: episode.artist,
      artwork: [{ src: episode.cover_art_url, sizes: '512x512', type: 'image/jpeg' }]
    });
  }
}

function createRow(episode, index) {
  const row = document.createElement('button');
  row.className = 'row';
  const image = document.createElement('img');
  image.loading = 'lazy';
  image.alt = '';
  image.src = episode.cover_art_url;
  const text = document.createElement('span');
  text.className = 'row-text';
  const tag = document.createElement('span');
  tag.className = 'row-tag';
  for (const [name, value] of [['row-title', episode.name], ['row-meta', episodeDetails(episode)]]) {
    const line = document.createElement('span');
    line.className = name;
    line.textContent = value;
    text.append(line);
  }
  row.append(image, text, tag);
  row.addEventListener('click', () => {
    if (index === current && ready) {
      togglePlay();
    } else {
      loadEpisode(index, true);
    }
  });
  return row;
}

// Hidden episodes are also skipped when one episode runs into the next
function showRows() {
  const hidePlayed = byId('hide-played').checked;
  episodes.forEach((episode, index) => {
    const row = rows[index];
    const isCurrent = index === current;
    row.hidden = Boolean((podcast && episode.artist !== podcast) || (hidePlayed && episode.played));
    row.classList.toggle('current', isCurrent);
    row.querySelector('.row-tag').textContent = isCurrent && !audio.paused ? 'Playing' : episode.played ? 'Played' : '';
  });
  byId('no-episodes').hidden = rows.some((row) => !row.hidden);
  for (const chip of byId('podcast-filters').children) {
    chip.setAttribute('aria-pressed', chip.dataset.podcast === podcast);
  }
}

function connectFilters() {
  const hidePlayed = byId('hide-played');
  hidePlayed.checked = localStorage.getItem(HIDE_PLAYED_KEY) === '1';
  hidePlayed.addEventListener('change', () => {
    localStorage.setItem(HIDE_PLAYED_KEY, hidePlayed.checked ? '1' : '0');
    showRows();
  });
  for (const chip of byId('podcast-filters').children) {
    chip.addEventListener('click', () => {
      podcast = chip.dataset.podcast;
      // Keeps the choice after a reload, without leaving the page and stopping playback
      history.replaceState(null, '', podcast ? `?podcast=${encodeURIComponent(podcast)}` : window.location.pathname);
      showRows();
    });
  }
}

// The big player is part of the page's history, so a phone's back button closes it
// instead of leaving the page and stopping playback
function showView() {
  const open = window.location.hash === '#player' && current !== -1;
  byId('player-view').hidden = !open;
  byId('episodes-view').hidden = open;
  window.scrollTo(0, 0);
}

function togglePlayerView() {
  if (window.location.hash === '#player') {
    history.back();
  } else {
    window.location.hash = 'player';
  }
}

// Speed //

function setSpeed(speed) {
  // The default is what the browser goes back to when it loads the next episode
  audio.defaultPlaybackRate = speed;
  audio.playbackRate = speed;
}

function restoreSpeed() {
  const select = byId('speed-select');
  const saved = localStorage.getItem(SPEED_KEY);
  if ([...select.options].some((option) => option.value === saved)) select.value = saved;
  setSpeed(Number(select.value));
  select.addEventListener('change', () => {
    localStorage.setItem(SPEED_KEY, select.value);
    setSpeed(Number(select.value));
  });
}

// Controls //

function connectAudio() {
  audio.addEventListener('timeupdate', () => {
    showProgress();
    if (!audio.paused && Math.abs(audio.currentTime - lastSaved) >= SAVE_INTERVAL) savePosition();
  });
  audio.addEventListener('seeked', () => savePosition());
  for (const name of ['seeked', 'playing', 'pause', 'ratechange', 'durationchange']) {
    audio.addEventListener(name, showLockScreenPosition);
  }
  // Reaching the end also counts as a pause, but that is handled by ended
  audio.addEventListener('pause', () => {
    if (!audio.ended) savePosition();
  });
  for (const name of ['play', 'pause', 'ended', 'emptied']) {
    audio.addEventListener(name, showPlaying);
  }
  audio.addEventListener('ended', episodeEnded);
  window.addEventListener('pagehide', () => savePosition());
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) savePosition();
  });
}

function connectButtons() {
  const actions = {
    'previous-episode': playPrevious,
    'next-episode': playNext,
    'skip-backward': () => seekTo(audio.currentTime - SKIP_SECONDS),
    'skip-forward': () => seekTo(audio.currentTime + SKIP_SECONDS),
    'toggle-play': togglePlay,
    'open-player': togglePlayerView,
    'close-player': togglePlayerView
  };
  for (const [id, action] of Object.entries(actions)) {
    byId(id).addEventListener('click', action);
  }
  const bar = byId('progress-bar');
  bar.addEventListener('input', () => {
    seeking = true;
    byId('current-time').textContent = formatTime(bar.value);
  });
  bar.addEventListener('change', () => {
    seeking = false;
    seekTo(Number(bar.value));
  });
  window.addEventListener('hashchange', showView);
}

// Lock screen, headphones and media keys
function connectMediaSession() {
  if (!('mediaSession' in navigator)) return;
  const actions = {
    play: play,
    pause: pause,
    seekbackward: () => seekTo(audio.currentTime - SKIP_SECONDS),
    seekforward: () => seekTo(audio.currentTime + SKIP_SECONDS),
    nexttrack: playNext,
    previoustrack: playPrevious,
    seekto: (details) => seekTo(details.seekTime)
  };
  for (const [name, action] of Object.entries(actions)) {
    try {
      navigator.mediaSession.setActionHandler(name, action);
    } catch (error) {
      console.log(`This browser has no ${name} control`);
    }
  }
}

rows = episodes.map(createRow);
byId('song-list').append(...rows);
connectFilters();
showRows();
if (episodes.length) {
  restoreSpeed();
  connectAudio();
  connectButtons();
  connectMediaSession();
  // Home links straight to an episode. Otherwise start at the top of the list
  const picked = episodes.findIndex((episode) => String(episode.id) === pageOptions.get('episode'));
  loadEpisode(picked === -1 ? Math.max(findEpisode(0, 1), 0) : picked, picked !== -1);
  showView();
}
