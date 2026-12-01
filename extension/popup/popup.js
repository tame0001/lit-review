(function () {
  'use strict';

  const MATCH_LABELS = {
    doi: 'Matched by DOI',
    arxiv: 'Matched by arXiv',
    title: 'Matched by Title',
  };

  let activeTabId = null;
  let currentSettings = {
    backendUrl: 'http://localhost:8000',
    frontendUrl: 'http://localhost:4200',
  };

  const els = {
    backendPill: document.getElementById('backend-pill'),
    offlineBanner: document.getElementById('offline-banner'),
    retryBtn: document.getElementById('retry-btn'),
    recheckBtn: document.getElementById('recheck-btn'),
    pageStatus: document.getElementById('page-status'),
    manualForm: document.getElementById('manual-form'),
    manualQuery: document.getElementById('manual-query'),
    manualSubmit: document.getElementById('manual-submit'),
    manualError: document.getElementById('manual-error'),
    manualResult: document.getElementById('manual-result'),
    settingsForm: document.getElementById('settings-form'),
    backendUrlInput: document.getElementById('backend-url'),
    frontendUrlInput: document.getElementById('frontend-url'),
    saveSettingsBtn: document.getElementById('save-settings-btn'),
    settingsStatus: document.getElementById('settings-status'),
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function renderBackendStatus(ping) {
    if (ping?.reachable) {
      els.backendPill.className = 'status-pill status-online';
      els.backendPill.textContent = `Online · ${ping.paperCount} papers`;
      els.offlineBanner.hidden = true;
    } else {
      els.backendPill.className = 'status-pill status-offline';
      els.backendPill.textContent = 'Offline';
      els.offlineBanner.hidden = false;
    }
  }

  function appendMetaLine(list, label, value, isMono = false) {
    if (!value) return;
    const row = el('div', 'meta-line');
    row.appendChild(el('span', 'meta-label', `${label}:`));
    row.appendChild(el('span', isMono ? 'mono' : '', value));
    list.appendChild(row);
  }

  function createActionButtons(paper) {
    const actions = el('div', 'actions-row');

    const openBtn = el('button', 'btn btn-primary', 'Open in Lit Review');
    openBtn.type = 'button';
    if (paper.has_obsidian_note) {
      openBtn.addEventListener('click', async () => {
        const base = currentSettings.frontendUrl.replace(/\/+$/, '');
        const url = `${base}/papers/${encodeURIComponent(paper.citekey)}`;
        await chrome.tabs.create({ url });
      });
    } else {
      openBtn.disabled = true;
      openBtn.title = 'No Obsidian note synced yet';
    }
    actions.appendChild(openBtn);

    const copyBtn = el('button', 'btn btn-secondary', 'Copy @citekey');
    copyBtn.type = 'button';
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(`@${paper.citekey}`);
        copyBtn.textContent = 'Copied!';
        setTimeout(() => {
          copyBtn.textContent = 'Copy @citekey';
        }, 1500);
      } catch {
        copyBtn.textContent = 'Copy failed';
      }
    });
    actions.appendChild(copyBtn);

    return actions;
  }

  function renderPaperMatch(container, paper, matchType) {
    clearNode(container);

    const badgeRow = el('div', 'badge-row');
    const isRead = paper.status === 'read';
    badgeRow.appendChild(
      el('span', `badge ${isRead ? 'badge-read' : 'badge-unread'}`, isRead ? 'Read ✓' : 'Unread · In DB')
    );
    if (MATCH_LABELS[matchType]) {
      badgeRow.appendChild(el('span', 'match-tag', MATCH_LABELS[matchType]));
    }
    container.appendChild(badgeRow);

    container.appendChild(el('p', 'paper-title', paper.title));

    const metaList = el('div', 'meta-list');
    const authorYear = [paper.author_short, paper.year].filter(Boolean).join(' · ');
    appendMetaLine(metaList, 'Author', authorYear);
    appendMetaLine(metaList, 'Citekey', `@${paper.citekey}`, true);
    appendMetaLine(metaList, 'DOI', paper.doi, true);
    container.appendChild(metaList);

    container.appendChild(createActionButtons(paper));

    if (!paper.has_obsidian_note) {
      container.appendChild(el('p', 'hint-text', 'No Obsidian note synced yet (run make sync to view detail).'));
    }
  }

  function renderDetectedSummary(container, extracted) {
    if (!extracted) return;
    const metaList = el('div', 'meta-list');
    appendMetaLine(metaList, 'Title', extracted.title);
    appendMetaLine(metaList, 'DOI', extracted.doi, true);
    appendMetaLine(metaList, 'arXiv', extracted.arxiv_id, true);
    if (metaList.childElementCount > 0) {
      container.appendChild(metaList);
    }
  }

  function renderCurrentPage(state, tab) {
    clearNode(els.pageStatus);

    if (!tab?.url || (globalThis.LitReviewExtract && globalThis.LitReviewExtract.isLocalhostUrl(tab.url))) {
      els.pageStatus.appendChild(el('p', 'muted-text', 'No academic paper detected on this page.'));
      return;
    }

    if (!state || !state.isAcademicPaper) {
      els.pageStatus.appendChild(el('p', 'muted-text', 'No academic paper detected on this page.'));
      return;
    }

    if (state.reachable === false) {
      const badgeRow = el('div', 'badge-row');
      badgeRow.appendChild(el('span', 'badge badge-offline', 'Backend Offline'));
      els.pageStatus.appendChild(badgeRow);
      renderDetectedSummary(els.pageStatus, state.extracted);
      els.pageStatus.appendChild(el('p', 'hint-text', "Couldn't check this paper while the backend is offline."));
      return;
    }

    if (state.lookup?.found && state.lookup.paper) {
      renderPaperMatch(els.pageStatus, state.lookup.paper, state.lookup.match_type);
      return;
    }

    const badgeRow = el('div', 'badge-row');
    badgeRow.appendChild(el('span', 'badge badge-new', 'New Paper · Not in DB'));
    els.pageStatus.appendChild(badgeRow);
    renderDetectedSummary(els.pageStatus, state.extracted);
  }

  function setManualError(message) {
    if (message) {
      els.manualError.textContent = message;
      els.manualError.hidden = false;
      els.manualQuery.setAttribute('aria-invalid', 'true');
      els.manualQuery.setAttribute('aria-describedby', 'manual-error');
    } else {
      els.manualError.textContent = '';
      els.manualError.hidden = true;
      els.manualQuery.removeAttribute('aria-invalid');
      els.manualQuery.removeAttribute('aria-describedby');
    }
  }

  async function refreshCurrentTab(recheck = false) {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    activeTabId = typeof tab?.id === 'number' ? tab.id : null;

    const canRecheck =
      activeTabId !== null &&
      Boolean(tab?.url) &&
      !(globalThis.LitReviewExtract && globalThis.LitReviewExtract.isLocalhostUrl(tab.url));
    els.recheckBtn.hidden = !canRecheck;

    const message = recheck && canRecheck
      ? { type: 'RECHECK_TAB', tabId: activeTabId }
      : { type: 'GET_TAB_STATE', tabId: activeTabId, includePing: true };

    const res = await chrome.runtime.sendMessage(message);
    if (res?.settings) {
      currentSettings = res.settings;
      els.backendUrlInput.value = currentSettings.backendUrl;
      els.frontendUrlInput.value = currentSettings.frontendUrl;
    }
    if (res?.ping) {
      renderBackendStatus(res.ping);
    }
    renderCurrentPage(res?.state || null, tab);
  }

  els.retryBtn.addEventListener('click', async () => {
    els.retryBtn.disabled = true;
    try {
      await refreshCurrentTab(true);
    } finally {
      els.retryBtn.disabled = false;
    }
  });

  els.recheckBtn.addEventListener('click', async () => {
    els.recheckBtn.disabled = true;
    try {
      await refreshCurrentTab(true);
    } finally {
      els.recheckBtn.disabled = false;
    }
  });

  els.manualQuery.addEventListener('input', () => {
    setManualError('');
  });

  els.manualForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const query = els.manualQuery.value.trim();
    if (!query) {
      setManualError('Enter a DOI, doi.org URL, arXiv ID, or exact title.');
      els.manualQuery.focus();
      return;
    }

    setManualError('');
    els.manualSubmit.disabled = true;
    els.manualResult.hidden = false;
    clearNode(els.manualResult);
    els.manualResult.appendChild(el('p', 'muted-text', 'Checking database…'));

    try {
      const res = await chrome.runtime.sendMessage({ type: 'MANUAL_LOOKUP', query });
      clearNode(els.manualResult);

      if (!res?.reachable) {
        renderBackendStatus({ reachable: false });
        const badgeRow = el('div', 'badge-row');
        badgeRow.appendChild(el('span', 'badge badge-offline', 'Backend Offline'));
        els.manualResult.appendChild(badgeRow);
        els.manualResult.appendChild(el('p', 'hint-text', 'Backend unreachable — start with make backend.'));
        return;
      }

      if (res.result?.found && res.result.paper) {
        renderPaperMatch(els.manualResult, res.result.paper, res.result.match_type);
      } else {
        const badgeRow = el('div', 'badge-row');
        badgeRow.appendChild(el('span', 'badge badge-new', 'Not in DB'));
        els.manualResult.appendChild(badgeRow);
        els.manualResult.appendChild(el('p', 'muted-text', 'No exact match found in your database.'));
      }
    } finally {
      els.manualSubmit.disabled = false;
    }
  });

  els.settingsForm.addEventListener('input', () => {
    els.settingsStatus.textContent = '';
  });

  els.settingsForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!els.settingsForm.reportValidity()) return;

    els.saveSettingsBtn.disabled = true;
    try {
      const saved = await chrome.runtime.sendMessage({
        type: 'SAVE_SETTINGS',
        settings: {
          backendUrl: els.backendUrlInput.value,
          frontendUrl: els.frontendUrlInput.value,
        },
      });
      if (saved?.settings) {
        currentSettings = saved.settings;
        els.backendUrlInput.value = currentSettings.backendUrl;
        els.frontendUrlInput.value = currentSettings.frontendUrl;
      }
      const ping = await chrome.runtime.sendMessage({ type: 'PING_BACKEND' });
      renderBackendStatus(ping);
      els.settingsStatus.textContent = 'Saved';
    } finally {
      els.saveSettingsBtn.disabled = false;
    }
  });

  document.addEventListener('DOMContentLoaded', async () => {
    try {
      await refreshCurrentTab(false);
    } catch {
      renderBackendStatus({ reachable: false });
      renderCurrentPage(null, null);
    }
  });
})();
