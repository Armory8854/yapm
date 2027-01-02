// The player. It is on every page, and pages.js keeps it there while the page changes
const SAVE_INTERVAL = 10;  // seconds of playback between saves
const CATCH_UP_INTERVAL = 30000;  // milliseconds between checks for a newer position while paused
const TAKE_OVER_TIME = 60000;     // milliseconds after pressing play that a newer position is still used
const SKIP_SECONDS = 30;
const ASK_INTERVAL = 15000;   // milliseconds between asking for the pauses of an episode
const SHORTEST_JUMP = 0.2;    // seconds. Shorter ones save nothing
const SPEED_KEY = 'yapm-speed';
const SKIP_SILENCE_KEY = 'yapm-skip-silence';
const HIDE_PLAYED_KEY = 'yapm-hide-played';
const ONLY_DOWNLOADED_KEY = 'yapm-only-downloaded';
const UNSAVED_KEY = 'yapm-unsaved';
const LAST_EPISODE_KEY = 'yapm-last-episode';
const LIST_STEP = 100;      // episodes to add to the list at a time
const DOWNLOAD_CHECK = 3000;  // milliseconds between checks while something downloads
const UNDO_TIME = 10000;       // milliseconds that marking episodes can be undone
const PREPARE_SECONDS = 60;    // how long before the end to get the next episode's details
const SLEEP_FADE = 10000;      // milliseconds that the sound fades out before the sleep timer stops it
const PLAY_ICON = 'M8 5v14l11-7z';
const LISTENING_KEY = 'yapm-listening-';
const LISTENING_INTERVAL = 60000;
const PAUSE_ICON = 'M6 5h4v14H6zM14 5h4v14h-4z';

const byId = (id) => document.getElementById(id);
// One audio element is reused for every episode. Phones only let a page keep
// playing on its own if it is the same element the user started
const audio = new Audio();
audio.preload = 'metadata';

let episodes = [];          // every episode that can be played, newest first
let current = null;         // the episode in the player
let queue = '';             // the podcast to keep playing, a group like group:3, or empty for all of them
let groups = new Map();     // the titles of the podcasts in each group, by names like group:3
let hidePlayed = localStorage.getItem(HIDE_PLAYED_KEY) === '1';
let onlyDownloaded = localStorage.getItem(ONLY_DOWNLOADED_KEY) === '1';
let oldestFirst = [];        // podcasts that are listed and played oldest first, '' for the list of all
let pendingOrder = Promise.resolve();
let pendingMarks = Promise.resolve();
let playedChanges = 0;       // goes up when a played mark changes here or is saved
let selected = null;         // ids of the selected episodes, or null when not selecting
let downloading = new Set();  // ids of episodes that are on their way
let pageTitle = document.title;
let seeking = false;        // the progress bar is being dragged
let lockScreenTime = 0;     // the position that the lock screen was last told
let playQueue = [];          // ids of the episodes that were lined up to play next, on any device
let beforeQueue = null;      // where to go on after them: the id of the episode before, and the ones done since
let playedPercent = 100;    // how far into an episode it counts as played, from the settings
let pastMark = false;       // the episode got that far, so it is not marked again until it goes back
let chapters = [];
let speed = 1;
let usualSpeed = 1;         // chosen in this browser, for podcasts without their own
let ownSpeeds = new Map();  // by the title of the podcast, the same on every device
let pendingSpeed = Promise.resolve();
let pauses = [];            // [start, end] of each one to skip
let skipSilence = false;    // chosen in this browser
let silence = null;         // the pauses that the server found, and the length of its file
let canAsk = true;          // the server has not said that there is nothing to wait for
let asking = false;
let onServer = false;       // it plays from the server, not from the podcast's own
let streamCode = '';        // made up for each time that an episode is streamed through the server
let loadedAgain = 0;
let heard = 0;              // the last place that really played. Firefox jumps to the end when a stream breaks off
let pauseTimer = null;
let jumping = false;        // over a pause, which the user did not ask for
let ready = false;          // the episode is loaded and at its saved position
let playWhenReady = false;
let lastSaved = null;       // whole seconds, as stored in the database
let pendingSave = Promise.resolve();

// Only one window at a time can save the position of an episode, the last one where play was pressed.
// A name for this one. It is new every time YAPM is opened
const DEVICE = Math.random().toString(36).slice(2) + Date.now().toString(36);
let holding = false;        // the server knows that this window has the episode
let movedAway = false;      // another window took it
let takingOver = false;     // asking the server for it right now
let turn = 0;               // goes up each time, to ignore answers from before
let pressedAt = 0;          // when play was pressed, 0 if it wasn't yet
let lastTry = 0;
let picked = false;         // the user chose this position, so it is not replaced by a saved one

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
  });
}

// Positions and played marks the server has not confirmed yet, by episode id. A locked phone can
// lose its connection, so these are kept in the browser until they get through
let unsaved = {};
try {
  unsaved = JSON.parse(localStorage.getItem(UNSAVED_KEY)) || {};
} catch (error) {
  console.error(error);
}

async function sendUnsaved(id) {
  const entry = unsaved[id];
  try {
    if (entry.time) {
      // The age lets the server ignore this if another device has saved since
      const age = (Date.now() - entry.time) / 1000;
      const { device, claim } = entry;
      const sentTurn = turn;
      const response = await post('/current-time', { episode_id: Number(id), current_time: entry.seconds, age, device, claim });
      const { taken } = await response.json();
      if (device === DEVICE && Number(id) === current?.id && sentTurn === turn) {
        if (!taken) holding = true;
        else if (holding) moveAway();
        else if (!audio.paused) takeOver();
      }
    }
    if (entry.played) await post('/episode-played', { episode_id: Number(id) });
    // Something newer may have come in while this was on its way
    if (unsaved[id] !== entry) return;
    delete unsaved[id];
    if (entry.played) playedChanges++;
    localStorage.setItem(UNSAVED_KEY, JSON.stringify(unsaved));
  } catch (error) {
    console.error(error);
  }
}

function save(id, changes) {
  unsaved[id] = { ...unsaved[id], ...changes };
  localStorage.setItem(UNSAVED_KEY, JSON.stringify(unsaved));
  return sendUnsaved(id);
}

const sendAllUnsaved = () => Promise.all(Object.keys(unsaved).map(sendUnsaved));

// Listening stats //

// Counted here, because the server only sees positions, and those also change by skipping. Each row is the total for
// one episode on one day in this window, and is kept in the browser until the server has it
let row = null;
let countedTo = null;       // where the player was the last time, and when
let rowsSent = 0;

function today() {
  const now = new Date();
  return [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((part) => String(part).padStart(2, '0')).join('-');
}

function addToRow(name, seconds) {
  if (seconds <= 0) return;
  if (row?.day !== today() || row.episode !== current.id) {
    storeRow();
    row = { id: `${DEVICE}-${Date.now().toString(36)}`, day: today(), episode: current.id, seconds: 0, speed_saved: 0, silence_saved: 0 };
  }
  row[name] += seconds;
}

// Everything since the last time. Runs a few times each second, and before each jump
function countListening() {
  const place = audio.currentTime;
  const time = Date.now();
  if (ready && countedTo && !audio.seeking) {
    const played = place - countedTo.place;
    const listened = played / countedTo.speed;
    // More than the clock says was a jump
    if (played > 0 && listened < (time - countedTo.time) / 1000 + 1) {
      addToRow('seconds', listened);
      addToRow('speed_saved', played - listened);
    }
  }
  countedTo = ready && !audio.seeking ? { place, time, speed } : null;
}

function storeRow() {
  if (row) localStorage.setItem(LISTENING_KEY + row.id, JSON.stringify(row));
}

async function sendListening() {
  storeRow();
  rowsSent = Date.now();
  const keys = Object.keys(localStorage).filter((key) => key.startsWith(LISTENING_KEY)).slice(0, 200);
  if (!keys.length) return;
  const stored = keys.map((key) => localStorage.getItem(key));
  try {
    await post('/listening', { listening: stored.map((text) => JSON.parse(text)) });
    // The one that still counts is stored again with its new total
    keys.forEach((key, i) => {
      if (localStorage.getItem(key) === stored[i]) localStorage.removeItem(key);
    });
  } catch (error) {
    console.error(error);
  }
}

function connectListening() {
  for (const name of ['timeupdate', 'pause', 'ratechange']) audio.addEventListener(name, countListening);
  // The position is already the new one here
  audio.addEventListener('seeking', () => { countedTo = null; });
  audio.addEventListener('timeupdate', () => {
    if (!audio.paused && Date.now() - rowsSent > LISTENING_INTERVAL) sendListening();
  });
  for (const name of ['pause', 'ended']) audio.addEventListener(name, sendListening);
  window.addEventListener('pagehide', sendListening);
  window.addEventListener('online', sendListening);
  sendListening();
}

// A finished episode starts from the beginning if it is ever played again
function savePosition(seconds = audio.ended ? 0 : audio.currentTime) {
  // Before ready, the position is still 0 and would overwrite the real one
  if (!ready) return;
  if (holding) picked = false;
  if (Math.floor(seconds) === lastSaved) return;
  if (!holding) {
    // The browser can also start playing by itself, for example after a phone call
    if (!pressedAt && !audio.paused) pressed();
    // Saves again after the server has answered
    if (!pressedAt || takingOver) return;
  }
  lastSaved = Math.floor(seconds);
  // Without a connection, this only counts if no other window has taken the episode since.
  // A place the user picked always counts, and so does playing here for a while
  const early = Date.now() - pressedAt < TAKE_OVER_TIME;
  pendingSave = save(current.id, { seconds, time: Date.now(), device: DEVICE, claim: !holding && (picked || !early) });
  // There may still be a newer position on the server
  if (!holding && early && !audio.paused && Date.now() - lastTry > SAVE_INTERVAL * 1000) takeOver();
}

// Goes to a position from the server. Starts over if that is already at the end
function goToSaved(position) {
  lastSaved = position;
  audio.currentTime = position < audio.duration - 2 ? position : 0;
  showProgress();
}

// Tells the server that the episode is played here now, and goes on from where another window left it
async function takeOver() {
  const { id } = current;
  const thisTurn = ++turn;
  // Then the server's position can be older than the one here
  const sending = Boolean(unsaved[id]?.time);
  holding = false;
  takingOver = true;
  lastTry = Date.now();
  try {
    const response = await apiFetch('/take-over', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ episode_id: id, device: DEVICE }),
      signal: AbortSignal.timeout(5000)
    });
    const { position, other } = await response.json();
    if (thisTurn !== turn) return;
    takingOver = false;
    holding = true;
    // Jumping would be confusing if it has been playing here for a while
    const early = Date.now() - pressedAt < TAKE_OVER_TIME;
    if (position !== lastSaved && early && !picked && (other || !sending)) goToSaved(position);
    else savePosition();
  } catch (error) {
    // Plays on from here. savePosition tries again
    console.error(error);
    if (thisTurn !== turn) return;
    takingOver = false;
    savePosition();
  }
}

function pressed() {
  pressedAt = Date.now();
  movedAway = false;
  return takeOver();
}

function moveAway() {
  holding = false;
  movedAway = true;
  pressedAt = 0;
  picked = false;
  pause();
  byId('chapter-name').textContent = 'Playing somewhere else. Press play to go on here';
}

// While paused, follows what another window saved
async function catchUp() {
  const idle = () => ready && !document.hidden && audio.paused && !audio.error && !seeking && !takingOver && !picked && !unsaved[current.id]?.time;
  if (!idle()) return;
  const { id } = current;
  const thisTurn = turn;
  const before = lastSaved;
  try {
    const position = await fetchPosition(id);
    if (!idle() || id !== current.id || thisTurn !== turn || before !== lastSaved || position === lastSaved) return;
    holding = false;
    pressedAt = 0;
    goToSaved(position);
  } catch (error) {
    console.error(error);
  }
}

async function fetchPosition(id) {
  await pendingSave;
  const response = await apiFetch(`/current-time?episode_id=${id}`);
  return (await response.json()).current_time_get || 0;
}

// An episode without working chapters should still play
async function fetchDetails(id) {
  try {
    const response = await apiFetch(`/episode-metadata?episode_id=${id}`);
    const { episode_chapters: found, episode_description: description, support_link: support, silence: pauseList } = await response.json();
    // The server's way of saying there are none
    const none = !found || (found.length === 1 && found[0].title === 'No Chapters');
    return { chapters: none ? [] : found, description, support, silence: pauseList };
  } catch (error) {
    console.error(error);
    return { chapters: [], description: '' };
  }
}

// Phones can put the browser to sleep in the silence between two episodes, and then keep
// pausing the next one. So everything the next one needs is here before this one ends
let upcoming = null;
let queueChecked = false;

function prepareNext() {
  if (!ready || !(audio.duration - audio.currentTime < PREPARE_SECONDS)) {
    upcoming = null;
    queueChecked = false;
    return;
  }
  // Another device may have changed what comes next
  if (!queueChecked) {
    queueChecked = true;
    refreshQueue();
  }
  const next = episodeAfter(1);
  if (!next || upcoming?.id === next.id) return;
  const prepared = { id: next.id, details: null };
  upcoming = prepared;
  // If this fails, the episode still loads the normal way
  Promise.all([fetchPosition(next.id), fetchDetails(next.id)])
    .then((details) => { prepared.details = details; })
    .catch(console.error);
}

// Queue //

let pendingQueue = Promise.resolve();
let queueChanges = 0;

function setQueue(ids) {
  playQueue = ids;
  markEpisodes();
}

// The queue as the server has it, unless it was changed here in the meantime
async function refreshQueue() {
  await pendingQueue;
  const changes = queueChanges;
  try {
    const ids = await (await apiFetch('/queue')).json();
    if (changes === queueChanges) setQueue(ids);
    dropPlaying();
  } catch (error) {
    console.error(error);
  }
}

// Sends only the change, because another device may have changed the queue too. One after the other
function changeQueue(action, ids, step = 0) {
  const change = ++queueChanges;
  pendingQueue = pendingQueue.then(async () => {
    const response = await post('/queue', { action, episode_ids: ids, step });
    const found = await response.json();
    if (change === queueChanges) setQueue(found);
    return true;
  }).catch((error) => {
    console.error(error);
    return false;
  });
  return pendingQueue;
}

// An episode leaves the queue once it plays
function dropPlaying() {
  if (!current || audio.paused || !playQueue.includes(current.id)) return;
  const { id } = current;
  setQueue(playQueue.filter((other) => other !== id));
  changeQueue('remove', [id]);
}

// What is playing can also still be in it, if another window plays it too
const queuedEpisodes = () => playQueue.filter((id) => id !== current?.id).map((id) => episodes.find((episode) => episode.id === id)).filter(Boolean);

async function addToQueue(action, added) {
  const ids = added.map((episode) => episode.id).filter((id) => id !== current?.id && !playQueue.includes(id));
  if (!ids.length) return;
  if (!await changeQueue(action, ids)) {
    showNotice('Could not change the queue. Check your connection and try again.');
    return;
  }
  showUndo(`${countEpisodes(ids.length)} ${action === 'next' ? 'will play next' : 'added to the queue'}`, () => changeQueue('remove', ids));
}

// Plays an episode from the queue, and remembers where to go on after it
function loadQueued(episode, autoplay) {
  const done = beforeQueue ? [...beforeQueue.done, current.id] : [];
  loadEpisode(episode, autoplay, current && { id: beforeQueue?.id ?? current.id, done });
}

function showQueue() {
  const queued = queuedEpisodes();
  const list = byId('queue-list');
  byId('queue').hidden = !queued.length;
  const key = JSON.stringify(queued.map((episode) => [episode.id, episode.length, episode.cover_art_url]));
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  // Rebuilding would lose the keyboard's place
  const focused = document.activeElement?.closest('#queue-list button')?.dataset.button;
  list.replaceChildren(...queued.map((episode, index) => createQueueRow(episode, index, queued.length)));
  if (focused) [...list.querySelectorAll('button')].find((button) => button.dataset.button === focused && !button.disabled)?.focus({ preventScroll: true });
}

function createQueueRow(episode, index, count) {
  const row = document.createElement('div');
  row.className = 'row';
  const main = createRowMain(episode);
  main.addEventListener('click', () => loadQueued(episode, true));
  row.append(main);
  for (const [name, label, disabled, action] of [
    ['up', 'Move up', index === 0, () => changeQueue('move', [episode.id], -1)],
    ['down', 'Move down', index === count - 1, () => changeQueue('move', [episode.id], 1)],
    ['remove', 'Remove from queue', false, () => changeQueue('remove', [episode.id])]
  ]) {
    const button = document.createElement('button');
    button.className = `round queue-${name}`;
    button.title = label;
    button.dataset.button = `${name} ${episode.id}`;
    button.setAttribute('aria-label', `${label}: ${episode.name}`);
    button.disabled = disabled;
    button.addEventListener('click', action);
    row.append(button);
  }
  return row;
}

let latestRefresh = 0;

async function refreshEpisodes() {
  const refresh = ++latestRefresh;
  refreshQueue();
  try {
    const speeds = ownSpeeds;
    // Anything that was just changed has to be saved before asking for it
    await pendingOrder;
    await pendingSpeed;
    // More can be marked while waiting
    let marks;
    do {
      marks = pendingMarks;
      await marks;
    } while (marks !== pendingMarks);
    const changes = playedChanges;
    const [found, order, percent, folders, newSpeeds] = await Promise.all(['/episodes', '/oldest-first', '/played-percent', '/groups', '/speeds'].map(async (url) => (await apiFetch(url)).json()));
    if (refresh !== latestRefresh) return;
    // Something was changed while the server was answering, so the answer may be too old
    if (changes !== playedChanges || speeds !== ownSpeeds) return refreshEpisodes();
    oldestFirst = order;
    playedPercent = percent;
    ownSpeeds = new Map(Object.entries(newSpeeds));
    groups = new Map(folders.map((group) => [`group:${group.id}`, new Set(group.podcasts)]));
    // Its group was deleted
    if (/^group:\d+$/.test(queue) && !groups.has(queue)) queue = '';
    // Finished here, but the server does not know it yet
    for (const episode of found) if (unsaved[episode.id]?.played) episode.played = 1;
    episodes = found;
    // Keeps playing even if it was removed
    current = episodes.find((episode) => episode.id === current?.id) || current;
    if (current) useSpeed();
    else loadFirstEpisode();
    showEpisodeList();
  } catch (error) {
    console.error(error);
  }
}

// Played marks //

const countEpisodes = (count) => `${count} ${count === 1 ? 'episode' : 'episodes'}`;

function setPlayed(ids, played) {
  const changing = new Set(ids);
  playedChanges++;
  for (const episode of episodes) if (changing.has(episode.id)) episode.played = played ? 1 : 0;
  // A mark from finishing an episode that is still waiting to be sent would undo this
  for (const id of ids) if (unsaved[id]?.played) unsaved[id] = { ...unsaved[id], played: undefined };
  localStorage.setItem(UNSAVED_KEY, JSON.stringify(unsaved));
  showEpisodeList();
}

// One after the other, so that an undo can't overtake what it undoes
function sendPlayed(ids, played) {
  setPlayed(ids, played);
  pendingMarks = pendingMarks.then(() => apiFetch('/episode-played', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ episode_ids: ids, played })
  })).catch((error) => {
    console.error(error);
    setPlayed(ids, !played);
    hideUndo();
    showNotice('Could not save that. Check your connection and try again.');
  });
}

let undoTimer = null;
let undo = null;

function hideUndo() {
  clearTimeout(undoTimer);
  byId('played-toast').hidden = true;
}

// Marks these episodes, and offers to undo it. Leaves out ones that are already marked that way
function markPlayed(marked, played) {
  const ids = marked.filter((episode) => Boolean(episode.played) !== played).map((episode) => episode.id);
  if (!ids.length) return;
  sendPlayed(ids, played);
  showUndo(`${countEpisodes(ids.length)} marked as ${played ? 'played' : 'unplayed'}`, () => sendPlayed(ids, !played));
}

function showUndo(text, action) {
  undo = action;
  byId('played-toast').hidden = false;
  byId('played-text').textContent = text;
  clearTimeout(undoTimer);
  undoTimer = setTimeout(hideUndo, UNDO_TIME);
}

// Played or unplayed episodes of the same podcast that came out before this one, in any order of the list
function olderEpisodes(id, played) {
  const index = episodes.findIndex((episode) => episode.id === id);
  return episodes.slice(index + 1).filter((episode) => episode.artist === episodes[index].artist && Boolean(episode.played) === played);
}

let menuEpisode = null;

function openMenu(id) {
  menuEpisode = episodes.find((episode) => episode.id === id);
  if (!menuEpisode) return;
  byId('menu-title').textContent = menuEpisode.name;
  const queued = playQueue.includes(id);
  byId('menu-next').hidden = byId('menu-queue').hidden = queued || id === current?.id;
  byId('menu-unqueue').hidden = !queued || id === current?.id;
  byId('menu-played').textContent = menuEpisode.played ? 'Mark as unplayed' : 'Mark as played';
  for (const [button, played] of [['menu-older-played', true], ['menu-older-unplayed', false]]) {
    // Only the ones that would change
    const count = olderEpisodes(id, !played).length;
    byId(button).hidden = !count;
    byId(button).textContent = `Mark ${countEpisodes(count)} before this as ${played ? 'played' : 'unplayed'}`;
  }
  // Not for what is in the player, because it may be playing from that file
  byId('menu-delete').hidden = !menuEpisode.downloaded || id === current?.id;
  byId('episode-menu').showModal();
}

function connectMenu() {
  const menu = byId('episode-menu');
  // Read again when clicked, because the list can change while the menu is open
  const find = () => episodes.find((episode) => episode.id === menuEpisode.id);
  for (const [button, action] of [
    ['menu-next', () => addToQueue('next', [menuEpisode])],
    ['menu-queue', () => addToQueue('add', [menuEpisode])],
    ['menu-unqueue', () => changeQueue('remove', [menuEpisode.id])],
    ['menu-delete', () => deleteDownload(menuEpisode)]
  ]) {
    byId(button).addEventListener('click', () => {
      menu.close();
      action();
    });
  }
  byId('menu-played').addEventListener('click', () => {
    menu.close();
    if (find()) markPlayed([find()], !menuEpisode.played);
  });
  for (const [button, played] of [['menu-older-played', true], ['menu-older-unplayed', false]]) {
    byId(button).addEventListener('click', () => {
      menu.close();
      if (find()) markPlayed(olderEpisodes(menuEpisode.id, !played), played);
    });
  }
  byId('menu-close').addEventListener('click', () => menu.close());
  // A click next to the menu counts as one on the dialog itself
  menu.addEventListener('click', (event) => {
    if (event.target === menu) menu.close();
  });
  window.addEventListener('popstate', () => menu.close());
  byId('played-undo').addEventListener('click', () => {
    hideUndo();
    undo();
  });
}

// Selecting //

function setSelecting(on) {
  selected = on ? new Set() : null;
  showSelection();
  byId(on ? 'select-cancel' : 'select-episodes').focus({ preventScroll: true });
}

function toggleSelected(id) {
  if (!selected.delete(id)) selected.add(id);
  showSelection();
}

function showSelection() {
  const list = byId('song-list');
  list.classList.toggle('selecting', Boolean(selected));
  byId('list-tools').hidden = Boolean(selected);
  byId('select-bar').hidden = !selected;
  for (const row of list.children) {
    const main = row.querySelector('.row-main');
    if (selected) main.setAttribute('aria-pressed', selected.has(Number(row.dataset.episode)));
    else main.removeAttribute('aria-pressed');
  }
  byId('select-count').textContent = `${selected?.size || 0} selected`;
  byId('select-played').disabled = byId('select-unplayed').disabled = byId('select-queue').disabled = !selected?.size;
}

function markSelected(played) {
  const marked = episodes.filter((episode) => selected.has(episode.id));
  setSelecting(false);
  markPlayed(marked, played);
}

// In the order of the list
function queueSelected() {
  const added = listedEpisodes().filter((episode) => selected.has(episode.id));
  if (oldestFirst.includes(shownPodcast())) added.reverse();
  setSelecting(false);
  addToQueue('add', added);
}

const allPlayed = (list) => list.length > 0 && list.every((episode) => episode.played);

// Everything the list is showing, also what is behind "Show more". Unplayed if all of it is played already
function markAll() {
  const listed = listedEpisodes();
  const played = !allPlayed(listed);
  const changing = listed.filter((episode) => Boolean(episode.played) !== played);
  const question = `Mark ${countEpisodes(changing.length)}${onlyDownloaded ? ' that you downloaded' : ''}${searchWords().length ? ' found by your search' : ''} from ${shownPodcast() ? byId('list-filter').selectedOptions[0]?.textContent || 'this list' : 'all your podcasts'} as ${played ? 'played' : 'unplayed'}?`;
  if (confirm(question)) markPlayed(changing, played);
}

// Downloads //

let downloadTimer = null;
let latestCheck = 0;
const pickedDownloads = new Set();  // downloads started here, to tell the user if one fails

// Keeps checking until nothing is downloading, and gets the new list when something finished
async function checkDownloads() {
  const check = ++latestCheck;
  clearTimeout(downloadTimer);
  try {
    const now = new Set(await (await apiFetch('/downloading')).json());
    if (check !== latestCheck) return;
    const finished = [...downloading].filter((id) => !now.has(id));
    downloading = now;
    if (finished.length) await refreshEpisodes();
    markEpisodes();
    for (const id of finished) {
      const failed = !episodes.find((episode) => episode.id === id)?.downloaded;
      if (pickedDownloads.delete(id) && failed) showNotice('An episode could not be downloaded. It may be gone, or the disk may be full.');
    }
  } catch (error) {
    console.error(error);
  }
  if (check !== latestCheck) return;
  if (downloading.size) downloadTimer = setTimeout(checkDownloads, DOWNLOAD_CHECK);
}

async function downloadEpisode(id) {
  downloading.add(id);
  markEpisodes();
  try {
    await apiFetch('/download-episode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ episode_id: id })
    });
  } catch (error) {
    console.error(error);
    downloading.delete(id);
    markEpisodes();
    showNotice('Could not start that download. Check your connection and try again.');
    return;
  }
  pickedDownloads.add(id);
  checkDownloads();
}

async function deleteDownload({ id, name, has_link: hasLink }) {
  const after = hasLink ? 'You can still stream it, or download it again if the podcast still has it.' : 'It has no link, so you can\'t get it back.';
  if (!confirm(`Delete the download of "${name}"? ${after}`)) return;
  try {
    const response = await fetch('/delete-download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ episode_id: id, device: DEVICE })
    });
    if (response.status === 409) {
      showNotice('That episode is playing on another device, so it was not deleted.');
      return;
    }
    if (!response.ok) throw new Error(`/delete-download returned ${response.status}`);
    refreshEpisodes();
  } catch (error) {
    console.error(error);
    showNotice('Could not delete that download. Check your connection and try again.');
  }
}

// Loading and playing //

function metadataLoaded() {
  return new Promise((resolve, reject) => {
    audio.addEventListener('loadedmetadata', resolve, { once: true });
    audio.addEventListener('error', () => reject(audio.error), { once: true });
  });
}

const needsServer = (episode) => skipSilence && !episode.downloaded;

// The file is only kept for an hour, and the connection can break off. Not again and again if that does not help
function loadAgain() {
  if (!streamCode || !playWhenReady || Date.now() - loadedAgain < 60000) return false;
  loadedAgain = Date.now();
  savePosition(heard);
  // That was the right place, so it is not saved again
  ready = false;
  loadEpisode(current, true, beforeQueue);
  return true;
}

async function loadEpisode(episode, autoplay, before = null) {
  savePosition();
  countListening();
  countedTo = null;
  const prepared = upcoming?.id === episode.id ? upcoming.details : null;
  upcoming = null;
  ready = false;
  seeking = false;
  pastMark = false;
  turn++;
  holding = movedAway = takingOver = picked = false;
  pressedAt = 0;
  playWhenReady = autoplay;
  current = episode;
  beforeQueue = before;
  chapters = [];
  canAsk = true;
  usePauses(null);
  lastSaved = null;
  showEpisode(episode);
  useSpeed();
  localStorage.setItem(LAST_EPISODE_KEY, JSON.stringify({ id: episode.id, queue, before }));

  // Load before waiting for anything, while the browser still counts this as a click
  const loaded = metadataLoaded();
  // Through the server if silence is skipped, so it can look for the pauses. It sends the browser on to the podcast's
  // own server if that does not work. Without playing it is not worth fetching, so play() does it then
  streamCode = needsServer(episode) && autoplay ? `${DEVICE}-${Date.now()}` : '';
  onServer = episode.downloaded || Boolean(streamCode);
  audio.src = streamCode ? `/stream/${episode.id}/${streamCode}` : episode.url;
  audio.load();
  if (prepared && autoplay) {
    // Starts at the saved position as soon as there is sound, without ever counting as paused
    audio.currentTime = prepared[0];
    audio.play().catch(console.error);
  }
  try {
    const [[position, details]] = await Promise.all([
      prepared || Promise.all([fetchPosition(episode.id), fetchDetails(episode.id)]),
      loaded
    ]);
    // Another episode was picked in the meantime
    if (current.id !== episode.id) return;
    chapters = details.chapters;
    // The server has already removed anything unsafe from this
    byId('description-full-text').innerHTML = details.description;
    showSupport(byId('support-podcast'), byId('support-podcast'), details.support);
    // Start over if it was already at the end
    const start = position < audio.duration - 2 ? position : 0;
    lastSaved = position;
    // It may already be playing from there
    if (!prepared || !autoplay || start !== position) audio.currentTime = start;
    ready = true;
    heard = audio.currentTime;
    usePauses(details.silence || null);
    askForPauses();
    showChapters();
    showProgress();
    showLockScreenPosition();
    if (playWhenReady) play();
  } catch (error) {
    if (current.id !== episode.id) return;
    console.error(error);
    // Its download may have been deleted after the list was loaded. Then it can be streamed
    if (episode.downloaded) {
      await refreshEpisodes();
      if (current.id !== episode.id) return;
      if (!current.downloaded) {
        loadEpisode(current, playWhenReady, before);
        return;
      }
    }
    if (loadAgain()) return;
    playWhenReady = false;
    byId('chapter-name').textContent = episode.downloaded ? 'Could not load this episode' : 'Could not stream this episode';
  }
}

function play() {
  playWhenReady = true;
  // A stream can break off when the connection drops. This picks it up from the saved position
  if (current && (audio.error || (needsServer(current) && !onServer))) {
    loadEpisode(current, true, beforeQueue);
    return;
  }
  // Browsers refuse to play until the user has clicked something
  if (!ready) return;
  // Starts right away, because a phone may not allow it after waiting for the server
  audio.play().catch(console.error);
  // Still paused if the browser did not allow it
  if (!audio.paused) pressed();
}

function pause() {
  playWhenReady = false;
  audio.pause();
}

function togglePlay() {
  if (audio.error || (ready ? audio.paused : !playWhenReady)) {
    play();
  } else {
    pause();
  }
}

function seekTo(seconds) {
  if (!ready) return;
  picked = true;
  jumping = false;
  countListening();
  heard = audio.currentTime = Math.min(Math.max(seconds, 0), audio.duration);
  if (audio.paused) pressed();
}

// From the newest position, which can be from another window
async function skip(seconds) {
  if (!ready) return;
  if (audio.paused) await pressed();
  seekTo(audio.currentTime + seconds);
}

// The list is a podcast, a group, or empty for everything
const isListed = (episode, list) => !list || (groups.has(list) ? groups.get(list).has(episode.artist) : episode.artist === list);

const isHidden = (episode, list) => Boolean(!isListed(episode, list) || (hidePlayed && episode.played));

// The closest episode in that direction that belongs with the podcast that is playing, or undefined.
// Downloaded episodes are never followed by a stream, because that could use up mobile data
function findEpisode(start, direction, from = current) {
  const done = beforeQueue ? [...beforeQueue.done, current.id] : [];
  for (let i = start; i >= 0 && i < episodes.length; i += direction) {
    if (from && !from.downloaded || episodes[i].downloaded) {
      if (!isHidden(episodes[i], queue) && !done.includes(episodes[i].id)) return episodes[i];
    }
  }
  return undefined;
}

// 1 for the next episode and -1 for the previous one. What the user lined up goes first,
// even streams. After that it goes on from the episode before those, in the order of its list
function episodeAfter(direction) {
  const before = beforeQueue && episodes.find((episode) => episode.id === beforeQueue.id);
  if (direction === 1 && queuedEpisodes().length) return queuedEpisodes()[0];
  if (direction === -1 && before) return before;
  const from = before || current;
  const step = oldestFirst.includes(queue) ? -direction : direction;
  return findEpisode(episodes.findIndex((episode) => episode.id === from.id) + step, step, from);
}

function playNext(autoplay = true) {
  const [queued] = queuedEpisodes();
  const next = queued || episodeAfter(1);
  if (queued) loadQueued(queued, autoplay);
  else if (next) loadEpisode(next, autoplay);
}

function playPrevious() {
  const previous = episodeAfter(-1);
  if (previous) loadEpisode(previous, true);
}

function finishEpisode() {
  save(current.id, { played: true });
  current.played = 1;
  showEpisodeList();
}

// Many episodes end with credits or ads that people skip. Marks only once, so that
// marking it as unplayed again during those still works
function checkPlayed() {
  if (!ready || audio.paused || audio.ended) return;
  const past = audio.currentTime >= audio.duration * playedPercent / 100;
  if (past && !pastMark && !current.played) finishEpisode();
  pastMark = past;
}

function episodeEnded() {
  // If the pauses are known, the server had all of it, so this is the real end
  if (!silence && heard < audio.duration - 10 && loadAgain()) return;
  savePosition();
  playWhenReady = false;
  finishEpisode();
  // The next one is ready for when play is pressed again
  playNext(!sleepAtEnd);
  if (sleepAtEnd) setSleep('');
}

// The user picked an episode. After it, the player goes on with the same podcast, or with all of them
async function pickEpisode(id, podcast) {
  queue = podcast;
  if (current?.id === id && ready) {
    togglePlay();
    return;
  }
  // It may have finished downloading after the list was loaded
  if (!episodes.some((episode) => episode.id === id)) await refreshEpisodes();
  const episode = episodes.find((other) => other.id === id);
  if (episode) loadEpisode(episode, true);
}

// Continues with the last episode, or starts at the top of the list
function loadFirstEpisode() {
  const linked = Number(new URLSearchParams(window.location.search).get('episode'));
  let last = {};
  try {
    last = JSON.parse(localStorage.getItem(LAST_EPISODE_KEY)) || {};
  } catch (error) {
    console.error(error);
  }
  const find = (id) => episodes.find((episode) => episode.id === id);
  if (!find(linked) && find(last.id)) queue = /^group:\d+$/.test(last.queue) && !groups.has(last.queue) ? '' : last.queue || '';
  const episode = find(linked) || find(last.id) || findEpisode(0, 1) || episodes.find((other) => other.downloaded);
  if (!episode) return;
  loadEpisode(episode, Boolean(find(linked)), episode.id === last.id && !find(linked) ? last.before : null);
  showView();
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
  // Some servers don't say how long a stream is
  const duration = Number.isFinite(audio.duration) ? audio.duration : current?.length;
  // While dragging, the bar and the time follow the finger instead
  if (!seeking) {
    bar.max = Math.floor(duration) || 1;
    bar.value = Math.floor(audio.currentTime);
    byId('current-time').textContent = formatTime(audio.currentTime);
  }
  byId('total-time').textContent = formatTime(duration);
  // After an error, a message is in place of the chapter
  if (!ready || audio.error || movedAway) return;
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
  showTitle();
  markEpisodes();
}

// The tab shows the episode while it plays, and the page otherwise
function showTitle() {
  document.title = current && !audio.paused ? `${current.artist} - ${current.name}` : pageTitle;
}

function setPageTitle(title) {
  pageTitle = title;
  showTitle();
}

// Without this, a lock screen can keep showing where the last episode was
function showLockScreenPosition() {
  if (!ready || !('mediaSession' in navigator) || !navigator.mediaSession.setPositionState) return;
  if (!Number.isFinite(audio.duration)) return;
  lockScreenTime = audio.currentTime;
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

// Hides the button if the podcast has no support link
function showSupport(link, container, url) {
  container.hidden = !url;
  if (url) link.href = url;
}

function showEpisode(episode) {
  byId('player-bar').hidden = false;
  byId('song-title').textContent = episode.name;
  byId('bar-title').textContent = episode.name;
  byId('song-meta').textContent = episodeDetails(episode);
  byId('song-image').src = episode.cover_art_url;
  byId('bar-image').src = episode.cover_art_url;
  byId('description-full-text').replaceChildren();
  byId('support-podcast').hidden = true;
  byId('chapter-name').textContent = '';
  showChapters();
  showTitle();
  markEpisodes();
  if ('mediaSession' in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: episode.name,
      artist: episode.artist,
      artwork: [{ src: episode.cover_art_url, sizes: '512x512', type: 'image/jpeg' }]
    });
  }
}

// The podcast that is picked on the Episodes page. It is in the address, so reloading keeps it
// The list on the Episodes page, as in isListed
function shownPodcast() {
  const address = new URLSearchParams(window.location.search);
  return address.has('group') ? `group:${address.get('group')}` : address.get('podcast') || '';
}

// The picture and text of an episode
function createRowMain(episode) {
  const main = document.createElement('button');
  main.className = 'row-main';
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
  main.append(image, text, tag);
  return main;
}

function createRow(episode) {
  const row = document.createElement('div');
  row.className = 'row';
  row.dataset.episode = episode.id;
  const main = createRowMain(episode);
  main.addEventListener('click', () => {
    if (selected) toggleSelected(episode.id);
    else pickEpisode(episode.id, shownPodcast());
  });
  row.append(main);
  if (!episode.downloaded) {
    const actions = document.createElement('span');
    actions.className = 'row-actions';
    for (const [name, label, action] of [
      ['stream', 'Stream', () => pickEpisode(episode.id, shownPodcast())],
      ['download', 'Download', () => downloadEpisode(episode.id)]
    ]) {
      const button = document.createElement('button');
      button.className = `button small ${name}`;
      button.textContent = label;
      button.setAttribute('aria-label', `${label} ${episode.name}`);
      button.addEventListener('click', action);
      actions.append(button);
    }
    row.append(actions);
  }
  const more = document.createElement('button');
  more.className = 'round more';
  more.title = 'More';
  more.setAttribute('aria-label', `More for ${episode.name}`);
  more.addEventListener('click', () => openMenu(episode.id));
  row.append(more);
  return row;
}

// Accents, capitals and apostrophes don't matter for searching
const searchable = (text) => text.normalize('NFD').replace(/[\u0300-\u036f'‘’]/g, '').toLowerCase();
const searchWords = () => searchable(byId('episode-search').value).split(/\s+/).filter(Boolean);

// The episodes that belong in the list on the Episodes page, newest first.
// A search has to find every word in the name of the episode or podcast
function listedEpisodes() {
  const podcast = shownPodcast();
  const words = searchWords();
  return episodes.filter((episode) => {
    if (isHidden(episode, podcast) || (onlyDownloaded && !episode.downloaded)) return false;
    if (!words.length) return true;
    const text = searchable(`${episode.name} ${episode.artist}`);
    return words.every((word) => text.includes(word));
  });
}

function noEpisodesText() {
  const filters = [hidePlayed && '"Hide played"', onlyDownloaded && '"Only downloaded"'].filter(Boolean);
  if (!searchWords().length) return 'No episodes to show.';
  return `No episodes found.${filters.length ? ` ${filters.join(' and ')} may be hiding some.` : ''}`;
}

// Only on the Episodes page
function showEpisodeList() {
  const list = byId('song-list');
  if (list) {
    const podcast = shownPodcast();
    const matching = listedEpisodes();
    const reversed = oldestFirst.includes(podcast);
    if (reversed) matching.reverse();
    byId('list-order').textContent = reversed ? '↑ Oldest first' : '↓ Newest first';
    // Whole feeds can be thousands of episodes, which is too much for a phone to show at once
    const shown = matching.slice(0, Number(list.dataset.limit) || LIST_STEP);
    byId('more-episodes').hidden = shown.length === matching.length;
    // Rebuilding would lose the keyboard's place, so only do it if something changed
    const key = JSON.stringify(shown.map((episode) => [episode.id, episode.length, episode.cover_art_url, episode.downloaded]));
    if (list.dataset.key !== key) {
      list.dataset.key = key;
      list.replaceChildren(...shown.map(createRow));
    }
    byId('no-episodes').hidden = shown.length > 0;
    byId('no-episodes').textContent = noEpisodesText();
    byId('mark-all').textContent = allPlayed(matching) ? 'Mark all unplayed' : 'Mark all played';
    byId('mark-all').disabled = !matching.length;
    byId('select-episodes').disabled = !shown.length;
    // Only what is on the screen can stay selected
    if (selected) selected = new Set(shown.map((episode) => episode.id).filter((id) => selected.has(id)));
    showSelection();
    byId('list-filter').value = podcast;
    showSupport(byId('support-shown').firstElementChild, byId('support-shown'), byId('list-filter').selectedOptions[0]?.dataset.support);
  }
  markEpisodes();
}

function showUpNext() {
  if (!current) return;
  showQueue();
  const next = episodeAfter(1);
  // The queue shows it already
  byId('next-episode').hidden = !next || queuedEpisodes().length > 0;
  byId('previous-episode').disabled = !episodeAfter(-1);
  if (!next) return;
  byId('next-title').textContent = next.name;
  byId('next-meta').textContent = episodeDetails(next);
  byId('next-image').src = next.cover_art_url;
}

// Marks what is playing and played, on any page that lists episodes
function markEpisodes() {
  showUpNext();
  const byEpisodeId = new Map(episodes.map((episode) => [episode.id, episode]));
  document.querySelectorAll('[data-episode]').forEach((row) => {
    const id = Number(row.dataset.episode);
    const isCurrent = id === current?.id;
    row.classList.toggle('current', isCurrent);
    const download = row.querySelector('.download');
    if (download) {
      download.disabled = downloading.has(id);
      download.textContent = download.disabled ? 'Downloading' : 'Download';
    }
    if (!byEpisodeId.has(id)) return;
    row.querySelector('.row-tag').textContent = isCurrent && !audio.paused ? 'Playing' : playQueue.includes(id) ? 'Queued' : byEpisodeId.get(id).played ? 'Played' : '';
  });
}

function setUpEpisodeList() {
  selected = null;
  if (!byId('song-list')) return;
  const checkbox = byId('hide-played');
  checkbox.checked = hidePlayed;
  checkbox.addEventListener('change', () => {
    hidePlayed = checkbox.checked;
    localStorage.setItem(HIDE_PLAYED_KEY, hidePlayed ? '1' : '0');
    showEpisodeList();
  });
  const downloadedCheckbox = byId('only-downloaded');
  downloadedCheckbox.checked = onlyDownloaded;
  downloadedCheckbox.addEventListener('change', () => {
    onlyDownloaded = downloadedCheckbox.checked;
    localStorage.setItem(ONLY_DOWNLOADED_KEY, onlyDownloaded ? '1' : '0');
    showEpisodeList();
  });
  const search = byId('episode-search');
  search.addEventListener('input', () => {
    delete byId('song-list').dataset.limit;
    showEpisodeList();
  });
  // Puts away a phone's keyboard
  search.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') search.blur();
  });
  byId('list-order').addEventListener('click', () => {
    const podcast = shownPodcast();
    oldestFirst = oldestFirst.includes(podcast) ? oldestFirst.filter((other) => other !== podcast) : [...oldestFirst, podcast];
    showEpisodeList();
    pendingOrder = post('/oldest-first', { podcast, oldest_first: oldestFirst.includes(podcast) }).catch((error) => {
      console.error(error);
      showNotice('Could not save the order. Check your connection and try again.');
    });
  });
  byId('select-episodes').addEventListener('click', () => setSelecting(true));
  byId('select-cancel').addEventListener('click', () => setSelecting(false));
  byId('select-queue').addEventListener('click', queueSelected);
  byId('select-played').addEventListener('click', () => markSelected(true));
  byId('select-unplayed').addEventListener('click', () => markSelected(false));
  byId('mark-all').addEventListener('click', markAll);
  byId('more-episodes').addEventListener('click', () => {
    const { dataset } = byId('song-list');
    dataset.limit = (Number(dataset.limit) || LIST_STEP) + LIST_STEP;
    showEpisodeList();
  });
  byId('list-filter').addEventListener('change', () => {
    const list = byId('list-filter').value;
    const address = groups.has(list) ? `?group=${list.slice('group:'.length)}` : list && `?podcast=${encodeURIComponent(list)}`;
    history.replaceState(history.state, '', address || window.location.pathname);
    shownPage = window.location.pathname + window.location.search;
    delete byId('song-list').dataset.limit;
    selected = null;
    showEpisodeList();
  });
  showEpisodeList();
}

// The big player is part of the history, so a phone's back button closes it
function showView() {
  const open = window.location.hash === '#player' && Boolean(current);
  byId('player-view').hidden = !open;
  byId('page').hidden = open;
}

function togglePlayerView() {
  if (window.location.hash === '#player') {
    history.back();
  } else {
    pushPage('#player');
    showView();
    window.scrollTo(0, 0);
  }
}

// Speed //

function setSpeed(chosen) {
  speed = chosen;
  // The default is what the browser goes back to when it loads the next episode
  audio.defaultPlaybackRate = speed;
  audio.playbackRate = speed;
  checkPauses();
}

// The podcast's own speed, or else the usual one
function useSpeed() {
  const chosen = ownSpeeds.get(current?.artist) ?? usualSpeed;
  byId('speed-select').value = chosen;
  byId('own-speed').checked = ownSpeeds.has(current?.artist);
  if (chosen !== speed) setSpeed(chosen);
}

// Without a speed, the podcast goes back to the usual one
function saveOwnSpeed(podcast, chosen) {
  // A new map, so refreshEpisodes can tell that it changed
  ownSpeeds = new Map(ownSpeeds);
  if (chosen) ownSpeeds.set(podcast, chosen);
  else ownSpeeds.delete(podcast);
  useSpeed();
  // One after the other, so that an older speed can't arrive last
  pendingSpeed = pendingSpeed.then(() => post('/speeds', { podcast, speed: chosen })).catch((error) => {
    console.error(error);
    showNotice('Could not save the speed. Check your connection and try again.');
  });
}

function connectSpeed() {
  const select = byId('speed-select');
  const saved = localStorage.getItem(SPEED_KEY);
  if ([...select.options].some((option) => option.value === saved)) usualSpeed = Number(saved);
  useSpeed();
  select.addEventListener('change', () => {
    const chosen = Number(select.value);
    if (byId('own-speed').checked) return saveOwnSpeed(current.artist, chosen);
    usualSpeed = chosen;
    localStorage.setItem(SPEED_KEY, select.value);
    useSpeed();
  });
  byId('own-speed').addEventListener('change', (event) => {
    saveOwnSpeed(current.artist, event.target.checked ? speed : null);
  });
}

// Skipping silence //

// Jumps over pauses. Playing them faster cuts off words, because browsers prepare the sound ahead of time.
// A jump takes about a tenth of a second, which is silent too

// found is what the server knows, or null if it did not look yet
function usePauses(found) {
  silence = found;
  jumping = false;
  // Another length means other ads, so the pauses would be in the wrong places
  const fits = silence && onServer && Math.abs(silence.length - audio.duration) < 5;
  pauses = skipSilence && fits ? silence.pauses : [];
  let note = '';
  if (skipSilence && current && ready) {
    if (silence && !fits) note = 'Not in this file';
    else if (!silence && canAsk && onServer) note = 'Looking for pauses';
    else if (!silence && streamCode) note = 'Not in this stream';
  }
  byId('silence-note').textContent = note;
  checkPauses();
}

// The server looks for the pauses when this is asked for the first time, which takes a minute or so
async function askForPauses() {
  if (!skipSilence || silence || !canAsk || asking || !ready || audio.paused || !onServer) return;
  const { id } = current;
  asking = true;
  try {
    const response = await post('/episode-silence', { episode_id: id, stream: streamCode });
    const answer = await response.json();
    if (ready && current.id === id) {
      canAsk = answer.pending;
      usePauses(answer.silence);
    }
  } catch (error) {
    // Asks again later
    console.error(error);
  }
  asking = false;
}

function connectSilence() {
  const box = byId('skip-silence');
  // Without ffmpeg on the server, the choice is not there
  skipSilence = !box.parentElement.hidden && localStorage.getItem(SKIP_SILENCE_KEY) === '1';
  box.checked = skipSilence;
  box.addEventListener('change', () => {
    skipSilence = box.checked;
    localStorage.setItem(SKIP_SILENCE_KEY, skipSilence ? '1' : '0');
    usePauses(silence);
    // A stream from the podcast's own server has to go through this one first
    if (current && needsServer(current) && !onServer && !audio.paused) loadEpisode(current, true, beforeQueue);
    else askForPauses();
  });
  audio.addEventListener('playing', askForPauses);
  setInterval(askForPauses, ASK_INTERVAL);
}

// Jumps if it is in a pause, or comes back when the next one starts
function checkPauses() {
  clearTimeout(pauseTimer);
  if (!ready || audio.paused || audio.seeking) return;
  const now = audio.currentTime;
  const pause = pauses.find(([, end]) => end > now + SHORTEST_JUMP);
  if (!pause) return;
  const [start, end] = pause;
  if (now < start) {
    pauseTimer = setTimeout(checkPauses, (start - now) / speed * 1000);
  } else if (isLoaded(end)) {
    countListening();
    addToRow('silence_saved', (end - now) / speed);
    jumping = true;
    audio.currentTime = end;
  }
}

// Waiting for the server would take longer than the pause
function isLoaded(seconds) {
  for (let i = 0; i < audio.buffered.length; i++) {
    if (audio.buffered.start(i) <= seconds && seconds + 1 < audio.buffered.end(i)) return true;
  }
  return false;
}

// Sleep timer //

let sleepAt = 0;            // when to stop, 0 if there is no time set
let sleepAtEnd = false;     // stop when the episode ends

function setSleep(choice) {
  sleepAtEnd = choice === 'end';
  sleepAt = Number(choice) ? Date.now() + Number(choice) * 60000 : 0;
  byId('sleep-select').value = choice;
  checkSleep();
}

function checkSleep() {
  const left = sleepAt - Date.now();
  if (sleepAt && left <= 0) {
    // The sound stays off until play is pressed, so it can't jump back up at the last moment
    pause();
    setSleep('');
    return;
  }
  if (!audio.paused) audio.volume = sleepAt ? Math.min(left / SLEEP_FADE, 1) : 1;
  const seconds = Math.ceil(left / 1000);
  byId('sleep-left').textContent = sleepAt ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` : '';
}

function connectSleep() {
  // Some browsers remember the choice when the page is refreshed, but the timer is gone
  setSleep('');
  byId('sleep-select').addEventListener('change', (event) => setSleep(event.target.value));
  audio.addEventListener('play', checkSleep);
  // Locked phones slow down timers, but this keeps coming while there is sound
  audio.addEventListener('timeupdate', checkSleep);
  setInterval(checkSleep, 1000);
}

// Controls //

function connectAudio() {
  audio.addEventListener('timeupdate', () => {
    if (ready && !audio.ended) heard = audio.currentTime;
    showProgress();
    prepareNext();
    checkPlayed();
    if (!audio.paused && Math.abs(audio.currentTime - lastSaved) >= SAVE_INTERVAL) savePosition();
    // Phones can miss the update when the next episode starts, and then stay at the end of the last one
    if (Math.abs(audio.currentTime - lockScreenTime) >= SAVE_INTERVAL) showLockScreenPosition();
  });
  audio.addEventListener('seeked', () => {
    // Jumps over pauses happen every few seconds, so those wait for the next save
    if (!jumping) savePosition();
    jumping = false;
  });
  // Also after waiting for data, when the timer is no longer right
  for (const name of ['timeupdate', 'playing', 'seeked']) {
    audio.addEventListener(name, checkPauses);
  }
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
  audio.addEventListener('playing', dropPlaying);
  audio.addEventListener('ended', episodeEnded);
  // Errors while loading are handled there
  audio.addEventListener('error', () => {
    if (!ready || loadAgain()) return;
    pause();
    byId('chapter-name').textContent = 'Connection lost. Press play to go on';
  });
  window.addEventListener('pagehide', () => savePosition());
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) savePosition();
    else {
      sendAllUnsaved().then(catchUp);
      refreshQueue();
    }
  });
  window.addEventListener('focus', catchUp);
  setInterval(catchUp, CATCH_UP_INTERVAL);
  setInterval(() => {
    if (!document.hidden) refreshQueue();
  }, CATCH_UP_INTERVAL);
  window.addEventListener('online', sendAllUnsaved);
}

function connectButtons() {
  const actions = {
    'previous-episode': playPrevious,
    'next-episode': () => playNext(),
    'skip-backward': () => skip(-SKIP_SECONDS),
    'skip-forward': () => skip(SKIP_SECONDS),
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
  // A touch can stop without a change, for example when it turns into scrolling or the phone locks.
  // The bar would then never move again. The delay lets a real change go first
  const stopSeeking = () => setTimeout(() => {
    seeking = false;
    showProgress();
  });
  for (const name of ['pointerup', 'pointercancel', 'touchend', 'touchcancel', 'blur']) {
    bar.addEventListener(name, stopSeeking);
  }
  document.addEventListener('visibilitychange', stopSeeking);
}

// Lock screen, headphones and media keys
function connectMediaSession() {
  if (!('mediaSession' in navigator)) return;
  const actions = {
    play: play,
    pause: pause,
    seekbackward: () => skip(-SKIP_SECONDS),
    seekforward: () => skip(SKIP_SECONDS),
    nexttrack: () => playNext(),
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

// Left over from the last visit. The first episode waits for this before it asks for its position
connectListening();
pendingSave = sendAllUnsaved();
connectSpeed();
connectSilence();
connectAudio();
connectSleep();
connectButtons();
connectMenu();
connectMediaSession();
