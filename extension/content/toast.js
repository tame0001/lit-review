(function () {
  'use strict';

  const HOST_ID = 'lit-review-toast-host';
  const TOAST_DURATION_MS = 7000;

  const STATUS_META = {
    read: { label: 'Read ✓', color: '#16a34a' },
    unread: { label: 'Unread · In DB', color: '#2563eb' },
    not_found: { label: 'Not in DB', color: '#64748b' },
    offline: { label: 'Backend Offline', color: '#d97706' },
  };

  function truncate(text, maxLen = 100) {
    if (!text || typeof text !== 'string') return '';
    const trimmed = text.trim();
    return trimmed.length > maxLen ? `${trimmed.slice(0, maxLen - 1)}…` : trimmed;
  }

  function createEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function buildStyles() {
    const style = document.createElement('style');
    style.textContent = `
      :host {
        all: initial;
        color-scheme: light dark;
      }
      .toast {
        position: fixed;
        right: 18px;
        bottom: 18px;
        z-index: 2147483647;
        width: 330px;
        max-width: calc(100vw - 36px);
        padding: 12px 14px;
        border-radius: 10px;
        border: 1px solid #cbd5e1;
        background: #ffffff;
        color: #0f172a;
        box-shadow: 0 10px 28px rgba(15, 23, 42, 0.18);
        font-family: system-ui, -apple-system, sans-serif;
        font-size: 13px;
        line-height: 1.4;
        opacity: 0;
        transform: translateY(8px);
        transition: opacity 140ms ease, transform 140ms ease;
        box-sizing: border-box;
      }
      .toast.visible {
        opacity: 1;
        transform: translateY(0);
      }
      @media (prefers-color-scheme: dark) {
        .toast {
          background: #1e293b;
          color: #f1f5f9;
          border-color: #334155;
          box-shadow: 0 10px 28px rgba(0, 0, 0, 0.45);
        }
        .meta, .query-note {
          color: #94a3b8;
        }
        .btn-secondary {
          border-color: #475569;
          color: #f1f5f9;
        }
        .btn-secondary:hover {
          background: rgba(148, 163, 184, 0.15);
        }
        .close-btn {
          color: #94a3b8;
        }
      }
      .top-row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
        margin-bottom: 6px;
      }
      .badge-group {
        display: flex;
        align-items: center;
        gap: 6px;
        flex-wrap: wrap;
      }
      .badge {
        display: inline-flex;
        align-items: center;
        padding: 2px 8px;
        border-radius: 999px;
        font-size: 11.5px;
        font-weight: 700;
        color: #ffffff;
      }
      .brand-tag {
        font-size: 11px;
        font-weight: 600;
        color: #64748b;
      }
      .close-btn {
        border: 0;
        background: transparent;
        color: #64748b;
        font: inherit;
        font-size: 16px;
        line-height: 1;
        padding: 2px 6px;
        border-radius: 4px;
        cursor: pointer;
      }
      .close-btn:focus-visible,
      .btn:focus-visible {
        outline: 2px solid #2563eb;
        outline-offset: 2px;
      }
      .title {
        margin: 0 0 4px;
        font-size: 13px;
        font-weight: 600;
        line-height: 1.35;
      }
      .meta, .query-note {
        margin: 0;
        font-size: 12px;
        color: #475569;
        word-break: break-word;
      }
      .mono {
        font-family: ui-monospace, monospace;
        font-size: 11.5px;
      }
      .actions {
        display: flex;
        align-items: center;
        gap: 8px;
        margin-top: 9px;
        flex-wrap: wrap;
      }
      .btn {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        padding: 5px 10px;
        border-radius: 6px;
        font: inherit;
        font-size: 12px;
        font-weight: 600;
        text-decoration: none;
        cursor: pointer;
      }
      .btn-primary {
        background: #1d4ed8;
        color: #ffffff;
        border: 1px solid transparent;
      }
      .btn-secondary {
        background: transparent;
        color: #0f172a;
        border: 1px solid #cbd5e1;
      }
      .btn-secondary:hover {
        background: rgba(100, 116, 139, 0.1);
      }
    `;
    return style;
  }

  function removeExistingHost() {
    const existing = document.getElementById(HOST_ID);
    if (existing) existing.remove();
  }

  function showToast(payload) {
    removeExistingHost();

    const host = document.createElement('div');
    host.id = HOST_ID;
    const shadow = host.attachShadow({ mode: 'open' });
    shadow.appendChild(buildStyles());

    const status = payload?.status || 'not_found';
    const statusInfo = STATUS_META[status] || STATUS_META.not_found;

    const toast = createEl('div', 'toast');
    toast.setAttribute('role', status === 'offline' ? 'alert' : 'status');

    let timerId = null;
    const dismiss = () => {
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
      host.remove();
    };
    const startTimer = () => {
      if (timerId !== null) clearTimeout(timerId);
      timerId = setTimeout(dismiss, TOAST_DURATION_MS);
    };

    toast.addEventListener('mouseenter', () => {
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
    });
    toast.addEventListener('mouseleave', startTimer);

    const topRow = createEl('div', 'top-row');
    const badgeGroup = createEl('div', 'badge-group');
    const badge = createEl('span', 'badge', statusInfo.label);
    badge.style.backgroundColor = statusInfo.color;
    badgeGroup.appendChild(badge);
    badgeGroup.appendChild(createEl('span', 'brand-tag', 'Lit Review'));
    topRow.appendChild(badgeGroup);

    const closeBtn = createEl('button', 'close-btn', '×');
    closeBtn.type = 'button';
    closeBtn.setAttribute('aria-label', 'Dismiss notification');
    closeBtn.addEventListener('click', dismiss);
    topRow.appendChild(closeBtn);
    toast.appendChild(topRow);

    const paper = payload?.paper;
    if ((status === 'read' || status === 'unread') && paper) {
      toast.appendChild(createEl('p', 'title', paper.title));
      const parts = [paper.author_short, paper.year].filter(Boolean).join(' · ');
      const metaLine = createEl('p', 'meta');
      if (parts) {
        metaLine.appendChild(document.createTextNode(`${parts} · `));
      }
      metaLine.appendChild(createEl('span', 'mono', `@${paper.citekey}`));
      toast.appendChild(metaLine);

      const actions = createEl('div', 'actions');
      if (paper.has_obsidian_note) {
        const base = (payload.frontendUrl || 'http://localhost:4200').replace(/\/+$/, '');
        const openLink = createEl('a', 'btn btn-primary', 'Open in Lit Review');
        openLink.href = `${base}/papers/${encodeURIComponent(paper.citekey)}`;
        openLink.target = '_blank';
        openLink.rel = 'noopener noreferrer';
        actions.appendChild(openLink);
      }

      const copyBtn = createEl('button', 'btn btn-secondary', 'Copy @citekey');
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
      toast.appendChild(actions);
    } else if (status === 'offline') {
      toast.appendChild(
        createEl('p', 'query-note', 'Lit Review backend unreachable — start with make backend.')
      );
    } else {
      const checked = truncate(payload?.query, 100);
      toast.appendChild(
        createEl('p', 'query-note', checked ? `Checked: ${checked}` : 'No exact match found.')
      );
    }

    shadow.appendChild(toast);
    (document.body || document.documentElement).appendChild(host);
    requestAnimationFrame(() => {
      toast.classList.add('visible');
    });
    startTimer();
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message?.type !== 'SHOW_TOAST') return undefined;
    showToast(message.payload);
    sendResponse({ ok: true });
    return false;
  });
})();
