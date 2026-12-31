// Swaps the page without a real page load, because that would stop the audio.
// Everything outside <main> and the menu stays in place
const pageScroll = new Map();  // scroll positions by history entry, for the back button
let pageKey = 0;
let shownPage = location.pathname + location.search;
let lastRequest = 0;
let submitting = false;

history.scrollRestoration = 'manual';
history.replaceState({ key: pageKey }, '');

const newPageKey = () => Math.max(pageKey, ...pageScroll.keys()) + 1;

// Moves to a new history entry without loading anything
function pushPage(url) {
  pageScroll.set(pageKey, window.scrollY);
  pageKey = newPageKey();
  history.pushState({ key: pageKey }, '', url);
}

function showNotice(text) {
  const notice = document.createElement('p');
  notice.className = 'notice error';
  notice.setAttribute('role', 'alert');
  notice.textContent = text;
  byId('page').querySelectorAll('.notice').forEach((old) => old.remove());
  byId('page').prepend(notice);
  window.scrollTo(0, 0);
}

// Returns false if the page could not be shown
async function loadPage(url, { options, push = true, scroll = 0 } = {}) {
  const request = ++lastRequest;
  byId('page').setAttribute('aria-busy', 'true');
  try {
    const response = await fetch(url, options);
    const finalUrl = new URL(response.url);
    // The session has ended
    if (response.status === 401 || ['/login', '/setup'].includes(finalUrl.pathname)) {
      location.href = '/login';
      return true;
    }
    const next = new DOMParser().parseFromString(await response.text(), 'text/html');
    // Something else was opened in the meantime
    if (request !== lastRequest) return true;
    if (!response.ok || !next.getElementById('page')) throw new Error(`${url} returned ${response.status}`);
    // fetch leaves out the #part of a link
    const hash = finalUrl.hash || new URL(url, location.href).hash;
    if (push) {
      const address = finalUrl.pathname + finalUrl.search + hash;
      if (finalUrl.pathname + finalUrl.search === shownPage && location.hash !== '#player') {
        history.replaceState({ key: pageKey }, '', address);
      } else {
        pushPage(address);
      }
    }
    shownPage = finalUrl.pathname + finalUrl.search;
    byId('page').replaceChildren(...next.getElementById('page').childNodes);
    document.querySelector('nav').replaceWith(next.querySelector('nav'));
    setPageTitle(next.title);
    showView();
    setUpPage();
    byId('page').focus({ preventScroll: true });
    const target = push && hash.length > 1 && byId(hash.slice(1));
    if (target) target.scrollIntoView();
    else window.scrollTo(0, scroll);
    return true;
  } catch (error) {
    console.error(error);
    if (request === lastRequest) showNotice('Could not load that. Check your connection and try again.');
    return false;
  } finally {
    if (request === lastRequest) byId('page').removeAttribute('aria-busy');
  }
}

document.addEventListener('click', (event) => {
  const link = event.target.closest('a[href]');
  if (!link || event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  if (link.target || link.hasAttribute('data-full-load')) return;
  // Links in show notes would replace the page and stop the audio
  if (link.origin !== location.origin) {
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return;
  }
  event.preventDefault();
  // Episodes on the home page play right there
  if (link.dataset.episode) {
    pickEpisode(Number(link.dataset.episode), link.dataset.list || '');
  } else {
    loadPage(link.href);
  }
});

document.addEventListener('submit', async (event) => {
  const form = event.target;
  // Prevented means the user said no to a question
  if (event.defaultPrevented || form.hasAttribute('data-full-load')) return;
  event.preventDefault();
  if (submitting) return;
  submitting = true;
  await loadPage(form.action, { options: { method: 'POST', body: new FormData(form) } });
  submitting = false;
});

window.addEventListener('popstate', async (event) => {
  pageScroll.set(pageKey, window.scrollY);
  pageKey = event.state?.key ?? newPageKey();
  const scroll = pageScroll.get(pageKey) || 0;
  if (location.pathname + location.search === shownPage) {
    showView();
    window.scrollTo(0, scroll);
  } else if (!await loadPage(location.href, { push: false, scroll })) {
    // The address already changed, so make sure a retry loads it
    shownPage = null;
  }
});

// Runs for every page that is shown //

function setUpPage() {
  setUpEpisodeList();
  setUpSettings();
  // Picks up episodes that finished downloading, and ones played on another device
  refreshEpisodes();
  checkDownloads();
}

function setUpSettings() {
  const all = byId('download_all');
  if (!all) return;
  const deletePlayed = byId('delete_played');
  // Numbers that would do nothing are hidden
  const showNumbers = () => {
    byId('max-downloads-setting').hidden = all.checked;
    byId('delete-days-setting').hidden = !deletePlayed.checked;
  };
  for (const checkbox of [all, deletePlayed]) checkbox.addEventListener('change', showNumbers);
  showNumbers();
  document.querySelectorAll('[data-step]').forEach((button) => {
    button.addEventListener('click', () => {
      const number = button.parentElement.querySelector('input');
      const value = (Number(number.value) || 0) + Number(button.dataset.step);
      number.value = Math.min(Math.max(value, Number(number.min)), Number(number.max || Infinity));
    });
  });
  // The number is only for "Newest", and Save only shows once something changed
  document.querySelectorAll('.limit').forEach((form) => {
    const number = form.elements.limit;
    const save = form.querySelector('button');
    const showNumber = () => {
      number.hidden = form.elements.choice.value !== 'some';
      number.disabled = number.hidden;
    };
    save.hidden = true;
    for (const name of ['input', 'change']) {
      form.addEventListener(name, () => { showNumber(); save.hidden = false; });
    }
    showNumber();
  });
}

setUpPage();
