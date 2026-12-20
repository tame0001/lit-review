(function () {
  'use strict';

  const extractUtils = globalThis.LitReviewExtract;
  if (!extractUtils) return;

  const OBSERVER_DEBOUNCE_MS = 250;
  const OBSERVER_MAX_MS = 4000;
  const GENERIC_IEEE_TITLE_RE = /^ieee\s*xplore\b/i;

  const ieeeFetchCache = new Map();
  let activeObserver = null;
  let observerDebounceTimer = null;
  let observerStopTimer = null;

  function cleanIeeeTitle(raw) {
    if (!raw || typeof raw !== 'string') return null;
    const cleaned = raw.replace(/\s+/g, ' ').trim();
    if (!cleaned || GENERIC_IEEE_TITLE_RE.test(cleaned)) return null;
    return cleaned;
  }

  function extractIeeeFromDom(urlInfo) {
    if (!urlInfo || !urlInfo.ieee_id) {
      return { doi: null, title: null };
    }

    let doi = null;
    let title = null;

    const inlineScripts = document.querySelectorAll('script:not([src])');
    for (const script of inlineScripts) {
      const parsed = extractUtils.extractIeeeMetadataFromText(
        script.textContent || '',
        urlInfo.ieee_id
      );
      if (parsed.found) {
        if (!doi && parsed.doi) doi = parsed.doi;
        if (!title && parsed.title) title = cleanIeeeTitle(parsed.title);
        if (doi && title) {
          return { doi, title };
        }
      }
    }

    const cached = ieeeFetchCache.get(urlInfo.ieee_id);
    if (cached) {
      if (!doi && cached.doi) doi = cached.doi;
      if (!title && cached.title) title = cleanIeeeTitle(cached.title);
    }

    if (!doi) {
      const doiLinks = document.querySelectorAll(
        '.stats-document-abstract-doi a[href], a[href*="doi.org/10."]'
      );
      for (const link of doiLinks) {
        const href = link.getAttribute('href') || '';
        const text = link.textContent || '';
        doi = extractUtils.extractDoiFromText(href) || extractUtils.extractDoiFromText(text);
        if (doi) break;
      }
    }

    if (!title) {
      const titleEls = document.querySelectorAll(
        'h1.document-title, .document-title h1, .document-title'
      );
      for (const el of titleEls) {
        title = cleanIeeeTitle(el.textContent || '');
        if (title) break;
      }
    }

    if (!title) {
      const ogTitleMeta = document.querySelector('meta[property="og:title"]');
      if (ogTitleMeta) {
        title = cleanIeeeTitle(ogTitleMeta.getAttribute('content') || '');
      }
    }

    return { doi, title };
  }

  async function fetchIeeeDocumentMetadata(ieeeId) {
    if (!ieeeId) return { doi: null, title: null };
    if (ieeeFetchCache.has(ieeeId)) {
      return ieeeFetchCache.get(ieeeId);
    }

    let result = { doi: null, title: null };
    try {
      const response = await fetch(`/document/${encodeURIComponent(ieeeId)}`, {
        credentials: 'same-origin',
      });
      if (response.ok) {
        const html = await response.text();
        const parsed = extractUtils.extractIeeeMetadataFromText(html, ieeeId);
        if (parsed.found) {
          result = {
            doi: parsed.doi || null,
            title: cleanIeeeTitle(parsed.title),
          };
        }
      }
    } catch {
      // Ignore network/abort failures and fall back to DOM/URL detection.
    }

    ieeeFetchCache.set(ieeeId, result);
    return result;
  }

  function readMetaMap() {
    const map = new Map();
    const metas = document.querySelectorAll('meta[name], meta[property]');
    for (const meta of metas) {
      const key = (meta.getAttribute('name') || meta.getAttribute('property') || '')
        .trim()
        .toLowerCase();
      const content = (meta.getAttribute('content') || '').trim();
      if (!key || !content) continue;
      if (!map.has(key)) {
        map.set(key, []);
      }
      map.get(key).push(content);
    }
    return map;
  }

  function hasScholarlyArticleType(typeValue) {
    if (!typeValue) return false;
    const types = Array.isArray(typeValue) ? typeValue : [typeValue];
    return types.some((entry) => {
      if (typeof entry !== 'string') return false;
      const tail = entry.split('/').pop();
      return tail === 'ScholarlyArticle';
    });
  }

  function extractDoiFromJsonLdNode(node) {
    const candidates = [];
    const pushValue = (val) => {
      if (!val) return;
      if (typeof val === 'string') {
        candidates.push(val);
      } else if (Array.isArray(val)) {
        for (const item of val) pushValue(item);
      } else if (typeof val === 'object') {
        if (typeof val.value === 'string') candidates.push(val.value);
        if (typeof val['@id'] === 'string') candidates.push(val['@id']);
      }
    };

    pushValue(node.identifier);
    pushValue(node.sameAs);
    pushValue(node.url);

    for (const candidate of candidates) {
      const doi = extractUtils.extractDoiFromText(candidate);
      if (doi) return doi;
    }
    return null;
  }

  function extractFromJsonLd() {
    const scripts = document.querySelectorAll('script[type="application/ld+json"]');
    for (const script of scripts) {
      const raw = (script.textContent || '').trim();
      if (!raw) continue;
      let parsed;
      try {
        parsed = JSON.parse(raw);
      } catch {
        continue;
      }

      const stack = Array.isArray(parsed) ? [...parsed] : [parsed];
      while (stack.length > 0) {
        const node = stack.shift();
        if (!node || typeof node !== 'object') continue;
        if (Array.isArray(node)) {
          stack.push(...node);
          continue;
        }
        if (Array.isArray(node['@graph'])) {
          stack.push(...node['@graph']);
        }
        if (hasScholarlyArticleType(node['@type'])) {
          const doi = extractDoiFromJsonLdNode(node);
          const title =
            (typeof node.headline === 'string' && node.headline.trim()) ||
            (typeof node.name === 'string' && node.name.trim()) ||
            null;
          return { found: true, doi, title };
        }
      }
    }
    return { found: false, doi: null, title: null };
  }

  function extractPageMetadata() {
    const meta = readMetaMap();

    let metaDoi = null;
    for (const key of ['citation_doi', 'prism.doi']) {
      for (const value of meta.get(key) || []) {
        metaDoi = extractUtils.normalizeDoi(value) || extractUtils.extractDoiFromText(value);
        if (metaDoi) break;
      }
      if (metaDoi) break;
    }
    if (!metaDoi) {
      for (const value of meta.get('dc.identifier') || []) {
        metaDoi = extractUtils.extractDoiFromText(value);
        if (metaDoi) break;
      }
    }

    let metaArxiv = null;
    for (const value of meta.get('citation_arxiv_id') || []) {
      metaArxiv = extractUtils.normalizeArxivId(value);
      if (metaArxiv) break;
    }

    const citationTitle = (meta.get('citation_title') || [])[0] || null;
    const dcTitle = (meta.get('dc.title') || [])[0] || null;
    const hasCitationMeta = Boolean(metaDoi || metaArxiv || citationTitle);

    const jsonLd = extractFromJsonLd();
    const urlInfo = extractUtils.extractFromUrl(location.href);
    const ieeeMeta = extractIeeeFromDom(urlInfo);

    const doi = metaDoi || jsonLd.doi || ieeeMeta.doi || urlInfo.doi || null;
    const arxivId = metaArxiv || urlInfo.arxiv_id || null;
    const isAcademicPaper = Boolean(
      doi || arxivId || hasCitationMeta || jsonLd.found || urlInfo.isAcademicUrl
    );
    const title = isAcademicPaper
      ? citationTitle || jsonLd.title || ieeeMeta.title || dcTitle || null
      : null;

    return {
      url: location.href,
      isAcademicPaper,
      doi,
      arxiv_id: arxivId,
      title,
    };
  }

  async function extractPageMetadataAsync() {
    const startUrl = location.href;
    const urlInfo = extractUtils.extractFromUrl(startUrl);
    const payload = extractPageMetadata();

    if (urlInfo.ieee_id && !payload.doi && !payload.title) {
      const fetched = await fetchIeeeDocumentMetadata(urlInfo.ieee_id);
      if (location.href === startUrl && (fetched.doi || fetched.title)) {
        return {
          ...payload,
          isAcademicPaper: true,
          doi: payload.doi || fetched.doi || null,
          title: payload.title || fetched.title || null,
        };
      }
    }

    return payload;
  }

  function stopMetadataObserver() {
    if (observerDebounceTimer !== null) {
      clearTimeout(observerDebounceTimer);
      observerDebounceTimer = null;
    }
    if (observerStopTimer !== null) {
      clearTimeout(observerStopTimer);
      observerStopTimer = null;
    }
    if (activeObserver) {
      activeObserver.disconnect();
      activeObserver = null;
    }
  }

  function observeLateAcademicMetadata(initialPayload) {
    stopMetadataObserver();
    const startUrl = location.href;
    const urlInfo = extractUtils.extractFromUrl(startUrl);
    if (
      !urlInfo.isAcademicUrl ||
      initialPayload.doi ||
      typeof MutationObserver === 'undefined' ||
      !document.documentElement
    ) {
      return;
    }

    let lastPayload = initialPayload;
    activeObserver = new MutationObserver(() => {
      if (location.href !== startUrl) {
        stopMetadataObserver();
        return;
      }
      if (observerDebounceTimer !== null) {
        clearTimeout(observerDebounceTimer);
      }
      observerDebounceTimer = setTimeout(() => {
        observerDebounceTimer = null;
        if (location.href !== startUrl) {
          stopMetadataObserver();
          return;
        }
        const nextPayload = extractPageMetadata();
        const doiImproved = Boolean(nextPayload.doi && nextPayload.doi !== lastPayload.doi);
        const titleImproved = Boolean(
          nextPayload.title && nextPayload.title !== lastPayload.title
        );
        if (doiImproved || titleImproved) {
          lastPayload = nextPayload;
          try {
            chrome.runtime
              .sendMessage({ type: 'PAGE_METADATA', payload: nextPayload })
              .catch(() => {});
          } catch {
            // Ignore if the extension context was reloaded or service worker is unavailable.
          }
        }
        if (nextPayload.doi) {
          stopMetadataObserver();
        }
      }, OBSERVER_DEBOUNCE_MS);
    });

    activeObserver.observe(document.documentElement, { childList: true, subtree: true });
    observerStopTimer = setTimeout(stopMetadataObserver, OBSERVER_MAX_MS);
  }

  async function reportMetadata() {
    try {
      const payload = await extractPageMetadataAsync();
      await chrome.runtime.sendMessage({ type: 'PAGE_METADATA', payload });
      observeLateAcademicMetadata(payload);
    } catch {
      // Ignore if the extension context was reloaded or service worker is unavailable.
    }
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message?.type !== 'REEXTRACT') return undefined;
    (async () => {
      const delayMs = Number(message.delayMs) || 0;
      if (delayMs > 0) {
        await new Promise((resolve) => setTimeout(resolve, delayMs));
      }
      const payload = await extractPageMetadataAsync();
      observeLateAcademicMetadata(payload);
      sendResponse({ ok: true, payload });
    })();
    return true;
  });

  reportMetadata();
})();
