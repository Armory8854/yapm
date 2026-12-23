// The player page. `songs` is filled in by podcasts.html
const SAVE_INTERVAL = 10;  // seconds of playback between saves
const SKIP_SECONDS = 30;
const SPEED_KEY = 'yapm-speed';

const byId = (id) => document.getElementById(id);
const podcast = new URLSearchParams(window.location.search).get('podcast');
const episodes = songs
  .filter((song) => !podcast || song.artist === podcast)
  .sort((a, b) => new Date(b.date) - new Date(a.date));

// One audio element is reused for every episode. Phones only let a page keep
// playing on its own if it is the same element the user started
const audio = new Audio();
audio.preload = 'metadata';

let rows = [];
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
    return (await response.json()).episode_chapters || [];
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
    if (rows[i].isConnected) return i;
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
  rows[current].querySelector('.played').textContent = '1';
  playWhenReady = false;
  const next = findEpisode(current + 1, 1);
  if (next !== -1) loadEpisode(next, true);
}

// Chapters //

function currentChapter() {
  return chapters.findLastIndex((chapter) => audio.currentTime >= chapter.startTime);
}

function skipToChapter(index) {
  if (!ready || !chapters.length) return;
  seekTo(chapters[Math.min(Math.max(index, 0), chapters.length - 1)].startTime);
  play();
}

// Display //

function formatTime(seconds) {
  const total = Math.floor(seconds) || 0;
  const pad = (number) => String(number).padStart(2, '0');
  return `${Math.floor(total / 3600)}:${pad(Math.floor(total / 60) % 60)}:${pad(total % 60)}`;
}

function showProgress() {
  const duration = audio.duration || 0;
  byId('current-time').textContent = formatTime(audio.currentTime);
  byId('total-time').textContent = formatTime(duration);
  byId('progress-bar').style.width = duration ? `${(audio.currentTime / duration) * 100}%` : '0%';
  if (!ready) return;
  const index = currentChapter();
  byId('chapter-name').textContent = index === -1 ? 'No Chapters Available' : `Chapter ${index}: ${chapters[index].title}`;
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

function showEpisode(episode) {
  byId('song-title').textContent = episode.name;
  byId('song-image').src = episode.cover_art_url;
  // The server has already removed anything unsafe from this
  byId('description-full-text').innerHTML = episode.description;
  byId('chapter-name').textContent = '';
  document.title = `${episode.artist} - ${episode.name}`;
  if (byId('now-playing')) byId('now-playing').removeAttribute('id');
  rows[current].id = 'now-playing';
  if ('mediaSession' in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: episode.name,
      artist: episode.artist,
      artwork: [{ src: episode.cover_art_url, sizes: '512x512', type: 'image/jpeg' }]
    });
  }
}

function createRow(episode, index) {
  const row = document.createElement('div');
  row.className = 'song';
  const columns = { artist: episode.artist, details: `${episode.date} - ${episode.name}`, played: episode.played };
  for (const [name, text] of Object.entries(columns)) {
    const column = document.createElement('p');
    column.className = name;
    column.textContent = text;
    row.appendChild(column);
  }
  row.addEventListener('click', () => {
    if (index === current && ready) {
      play();
    } else {
      loadEpisode(index, true);
    }
  });
  return row;
}

function hidePlayed() {
  episodes.forEach((episode, index) => {
    if (episode.played) rows[index].remove();
  });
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
    'previous-chapter': () => skipToChapter(currentChapter() - 1),
    'next-chapter': () => skipToChapter(currentChapter() + 1),
    'skip-backward': () => seekTo(audio.currentTime - SKIP_SECONDS),
    'skip-forward': () => seekTo(audio.currentTime + SKIP_SECONDS),
    'toggle-play': togglePlay,
    'hide-played': hidePlayed
  };
  for (const [id, action] of Object.entries(actions)) {
    byId(id).addEventListener('click', action);
  }
  byId('progress-bar-container').addEventListener('click', (event) => {
    const bar = event.currentTarget.getBoundingClientRect();
    seekTo(audio.duration * (event.clientX - bar.left) / bar.width);
  });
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
if (episodes.length) {
  restoreSpeed();
  connectAudio();
  connectButtons();
  connectMediaSession();
  loadEpisode(0, false);
} else {
  byId('song-title').textContent = 'No episodes downloaded yet';
}
