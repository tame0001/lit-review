importScripts('/shared/extract-utils.js');

const DEFAULT_SETTINGS = {
  backendUrl: 'http://localhost:8000',
  frontendUrl: 'http://localhost:4200',
};
const REQUEST_TIMEOUT_MS = 2500;

const BADGE_STYLES = {
  read: { text: '✓', color: '#16a34a' },
  unread: { text: 'IN', color: '#2563eb' },
  new: { text: 'NEW', color: '#64748b' },
  offline: { text: '!', color: '#d97706' },
  blank: { text: '', color: '#64748b' },
};

function sanitizeBaseUrl(rawUrl, fallback) {
  const candidate = typeof rawUrl === 'string' ? rawUrl.trim().replace(/\/+$/, '') : '';
  if (!candidate) return fallback;
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return fallback;
    return parsed.origin + parsed.pathname.replace(/\/+$/, '');
  } catch {
    return fallback;
  }
}

async function getSettings() {
  const stored = await chrome.storage.local.get(DEFAULT_SETTINGS);
  return {
    backendUrl: sanitizeBaseUrl(stored.backendUrl, DEFAULT_SETTINGS.backendUrl),
    frontendUrl: sanitizeBaseUrl(stored.frontendUrl, DEFAULT_SETTINGS.frontendUrl),
  };
}

async function saveSettings(partial) {
  const current = await getSettings();
  const next = {
    backendUrl: sanitizeBaseUrl(partial?.backendUrl, current.backendUrl),
    frontendUrl: sanitizeBaseUrl(partial?.frontendUrl, current.frontendUrl),
  };
  await chrome.storage.local.set(next);
  return next;
}

function tabStorageKey(tabId) {
  return `tab:${tabId}`;
}

async function getTabState(tabId) {
  const key = tabStorageKey(tabId);
  const data = await chrome.storage.session.get(key);
  return data[key] || null;
}

async function setTabState(tabId, state) {
  await chrome.storage.session.set({ [tabStorageKey(tabId)]: state });
}

async function clearTabState(tabId) {
  await chrome.storage.session.remove(tabStorageKey(tabId));
}

async function fetchJsonWithTimeout(url, options = {}) {
  const controller = new AbortController();
  const timerId = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(url, {
      ...options,
      signal: controller.signal,
    });
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    return await response.json();
  } finally {
    clearTimeout(timerId);
  }
}

async function pingBackend() {
  const { backendUrl } = await getSettings();
  try {
    const data = await fetchJsonWithTimeout(`${backendUrl}/api/papers/ping`, {
      method: 'GET',
    });
    return {
      reachable: true,
      paperCount: Number(data.paper_count) || 0,
      backendUrl,
    };
  } catch (err) {
    return {
      reachable: false,
      error: err?.message || 'Backend unreachable',
      backendUrl,
    };
  }
}

async function lookupBackend(payload) {
  const { backendUrl } = await getSettings();
  try {
    const result = await fetchJsonWithTimeout(`${backendUrl}/api/papers/lookup`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        doi: payload?.doi || null,
        arxiv_id: payload?.arxiv_id || null,
        title: payload?.title || null,
        query: payload?.query || null,
      }),
    });
    return { reachable: true, result, backendUrl };
  } catch (err) {
    return {
      reachable: false,
      result: null,
      error: err?.message || 'Backend unreachable',
      backendUrl,
    };
  }
}

async function applyBadge(tabId, style, title) {
  try {
    await chrome.action.setBadgeText({ tabId, text: style.text });
    await chrome.action.setBadgeBackgroundColor({ tabId, color: style.color });
    if (chrome.action.setBadgeTextColor) {
      await chrome.action.setBadgeTextColor({ tabId, color: '#ffffff' });
    }
    await chrome.action.setTitle({ tabId, title });
  } catch {
    // Tab may have closed while the async request was in flight.
  }
}

async function updateBadgeForState(tabId, state) {
  if (!state || !state.isAcademicPaper) {
    await applyBadge(tabId, BADGE_STYLES.blank, 'Lit Review Checker');
    return;
  }

  if (state.reachable === false) {
    const backendUrl = state.backendUrl || DEFAULT_SETTINGS.backendUrl;
    await applyBadge(
      tabId,
      BADGE_STYLES.offline,
      `Lit Review backend unreachable (${backendUrl})`
    );
    return;
  }

  const paper = state.lookup?.paper;
  if (state.lookup?.found && paper) {
    if (paper.status === 'read') {
      await applyBadge(tabId, BADGE_STYLES.read, `Read · @${paper.citekey} — ${paper.title}`);
    } else {
      await applyBadge(tabId, BADGE_STYLES.unread, `Unread · @${paper.citekey} — ${paper.title}`);
    }
    return;
  }

  await applyBadge(tabId, BADGE_STYLES.new, 'New paper (not in Lit Review DB)');
}

function sameExtractedIds(a, b) {
  if (!a || !b) return false;
  return (
    a.url === b.url &&
    (a.doi || null) === (b.doi || null) &&
    (a.arxiv_id || null) === (b.arxiv_id || null) &&
    (a.title || null) === (b.title || null)
  );
}

async function handleExtractedMetadata(tabId, extracted, { force = false } = {}) {
  if (!extracted || !extracted.isAcademicPaper) {
    const state = {
      url: extracted?.url || null,
      isAcademicPaper: false,
      extracted: extracted || null,
      reachable: null,
      lookup: null,
      checkedAt: Date.now(),
    };
    await setTabState(tabId, state);
    await updateBadgeForState(tabId, state);
    return state;
  }

  if (!force) {
    const existing = await getTabState(tabId);
    if (existing?.reachable === true && sameExtractedIds(existing.extracted, extracted)) {
      await updateBadgeForState(tabId, existing);
      return existing;
    }
  }

  const response = await lookupBackend({
    doi: extracted.doi,
    arxiv_id: extracted.arxiv_id,
    title: extracted.title,
  });

  const state = {
    url: extracted.url,
    isAcademicPaper: true,
    extracted,
    reachable: response.reachable,
    backendUrl: response.backendUrl,
    lookup: response.result,
    checkedAt: Date.now(),
  };

  await setTabState(tabId, state);
  await updateBadgeForState(tabId, state);
  return state;
}

async function recheckTab(tabId) {
  let tab;
  try {
    tab = await chrome.tabs.get(tabId);
  } catch {
    return null;
  }

  if (!tab?.url || LitReviewExtract.isLocalhostUrl(tab.url)) {
    return handleExtractedMetadata(tabId, {
      url: tab?.url || null,
      isAcademicPaper: false,
      doi: null,
      arxiv_id: null,
      title: null,
    });
  }

  try {
    const reply = await chrome.tabs.sendMessage(tabId, { type: 'REEXTRACT', delayMs: 0 });
    if (reply?.payload) {
      return await handleExtractedMetadata(tabId, reply.payload, { force: true });
    }
  } catch {
    // Content scripts cannot run in PDF viewer or restricted tabs; fall back to URL extraction.
  }

  const urlInfo = LitReviewExtract.extractFromUrl(tab.url);
  return handleExtractedMetadata(
    tabId,
    {
      url: tab.url,
      isAcademicPaper: urlInfo.isAcademicUrl,
      doi: urlInfo.doi,
      arxiv_id: urlInfo.arxiv_id,
      title: null,
    },
    { force: true }
  );
}

function buildContextLookupPayload(response, query, frontendUrl) {
  if (!response?.reachable) {
    return { status: 'offline', paper: null, matchType: 'none', query, frontendUrl };
  }
  const paper = response.result?.found ? response.result.paper : null;
  if (paper) {
    return {
      status: paper.status === 'read' ? 'read' : 'unread',
      paper,
      matchType: response.result.match_type,
      query,
      frontendUrl,
    };
  }
  return { status: 'not_found', paper: null, matchType: 'none', query, frontendUrl };
}

async function showNotificationFallback(payload) {
  const notifId = `lit-review-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  const iconUrl = chrome.runtime.getURL('icons/icon-128.png');
  const paper = payload.paper;

  let title = 'Lit Review — Not in DB';
  let message = payload.query ? `Checked: ${payload.query.slice(0, 120)}` : 'No exact match found.';

  if (payload.status === 'offline') {
    title = 'Lit Review — Backend Unreachable';
    message = 'Start the backend server with make backend.';
  } else if ((payload.status === 'read' || payload.status === 'unread') && paper) {
    const label = payload.status === 'read' ? 'Read ✓' : 'Unread · In DB';
    title = `Lit Review — ${label} (@${paper.citekey})`;
    const parts = [paper.title, [paper.author_short, paper.year].filter(Boolean).join(' · ')].filter(Boolean);
    message = parts.join('\n');
    if (paper.has_obsidian_note) {
      const base = (payload.frontendUrl || DEFAULT_SETTINGS.frontendUrl).replace(/\/+$/, '');
      const url = `${base}/papers/${encodeURIComponent(paper.citekey)}`;
      await chrome.storage.session.set({ [`notif:${notifId}`]: url });
    }
  }

  await chrome.notifications.create(notifId, {
    type: 'basic',
    iconUrl,
    title,
    message,
  });
}

chrome.runtime.onInstalled.addListener(async () => {
  try {
    await chrome.contextMenus.removeAll();
    chrome.contextMenus.create({
      id: 'check-selection',
      title: 'Check "%s" in Lit Review',
      contexts: ['selection'],
    });
    chrome.contextMenus.create({
      id: 'check-link',
      title: 'Check link in Lit Review',
      contexts: ['link'],
    });
  } catch (err) {
    console.warn('Failed to register context menus:', err);
  }
});

chrome.notifications.onClicked.addListener(async (notificationId) => {
  const key = `notif:${notificationId}`;
  const data = await chrome.storage.session.get(key);
  const url = data[key];
  if (url) {
    await chrome.tabs.create({ url });
    await chrome.storage.session.remove(key);
  }
  await chrome.notifications.clear(notificationId);
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  let query = '';
  if (info.menuItemId === 'check-selection') {
    query = (info.selectionText || '').trim();
  } else if (info.menuItemId === 'check-link') {
    query = (info.linkUrl || '').trim();
  }
  if (!query) return;

  const [response, settings] = await Promise.all([
    lookupBackend({ query }),
    getSettings(),
  ]);
  const payload = buildContextLookupPayload(response, query, settings.frontendUrl);

  if (typeof tab?.id === 'number') {
    try {
      await chrome.tabs.sendMessage(tab.id, { type: 'SHOW_TOAST', payload });
      return;
    } catch {
      // Content script unavailable (PDF viewer, chrome://, localhost); use notification fallback.
    }
  }

  await showNotificationFallback(payload);
});

chrome.tabs.onRemoved.addListener(async (tabId) => {
  await clearTabState(tabId);
});

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.url) {
    const existing = await getTabState(tabId);
    if (existing && existing.url !== changeInfo.url) {
      await clearTabState(tabId);
      await applyBadge(tabId, BADGE_STYLES.blank, 'Lit Review Checker');
    }
    if (!LitReviewExtract.isLocalhostUrl(changeInfo.url)) {
      try {
        const reply = await chrome.tabs.sendMessage(tabId, { type: 'REEXTRACT', delayMs: 400 });
        if (reply?.payload) {
          await handleExtractedMetadata(tabId, reply.payload);
        }
      } catch {
        // Ignore when navigating across full page loads before content script mounts.
      }
    }
  }

  if (changeInfo.status === 'complete' && tab?.url && !LitReviewExtract.isLocalhostUrl(tab.url)) {
    const urlInfo = LitReviewExtract.extractFromUrl(tab.url);
    if (!urlInfo.isAcademicUrl) return;
    const existing = await getTabState(tabId);
    if (existing && existing.url === tab.url && existing.reachable !== null) return;
    await handleExtractedMetadata(tabId, {
      url: tab.url,
      isAcademicPaper: true,
      doi: urlInfo.doi,
      arxiv_id: urlInfo.arxiv_id,
      title: null,
    });
  }
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    try {
      switch (message?.type) {
        case 'PAGE_METADATA': {
          if (!sender.tab?.id) {
            sendResponse({ ok: false, error: 'Missing sender tab' });
            return;
          }
          const state = await handleExtractedMetadata(sender.tab.id, message.payload);
          sendResponse({ ok: true, state });
          return;
        }
        case 'GET_TAB_STATE': {
          const tabId = message.tabId;
          const [state, settings, ping] = await Promise.all([
            typeof tabId === 'number' ? getTabState(tabId) : Promise.resolve(null),
            getSettings(),
            message.includePing ? pingBackend() : Promise.resolve(null),
          ]);
          sendResponse({ ok: true, state, settings, ping });
          return;
        }
        case 'RECHECK_TAB': {
          const state = await recheckTab(message.tabId);
          const ping = await pingBackend();
          sendResponse({ ok: true, state, ping });
          return;
        }
        case 'MANUAL_LOOKUP': {
          const response = await lookupBackend({ query: message.query });
          sendResponse({ ok: true, ...response });
          return;
        }
        case 'PING_BACKEND': {
          const ping = await pingBackend();
          sendResponse({ ok: true, ...ping });
          return;
        }
        case 'GET_SETTINGS': {
          const settings = await getSettings();
          sendResponse({ ok: true, settings });
          return;
        }
        case 'SAVE_SETTINGS': {
          const settings = await saveSettings(message.settings);
          sendResponse({ ok: true, settings });
          return;
        }
        default:
          sendResponse({ ok: false, error: 'Unknown message type' });
      }
    } catch (err) {
      sendResponse({ ok: false, error: err?.message || 'Internal error' });
    }
  })();
  return true;
});
