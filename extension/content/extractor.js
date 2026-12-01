(function () {
  'use strict';

  const extractUtils = globalThis.LitReviewExtract;
  if (!extractUtils) return;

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

    const doi = metaDoi || jsonLd.doi || urlInfo.doi || null;
    const arxivId = metaArxiv || urlInfo.arxiv_id || null;
    const isAcademicPaper = Boolean(
      doi || arxivId || hasCitationMeta || jsonLd.found || urlInfo.isAcademicUrl
    );
    const title = isAcademicPaper ? citationTitle || jsonLd.title || dcTitle || null : null;

    return {
      url: location.href,
      isAcademicPaper,
      doi,
      arxiv_id: arxivId,
      title,
    };
  }

  async function reportMetadata() {
    try {
      const payload = extractPageMetadata();
      await chrome.runtime.sendMessage({ type: 'PAGE_METADATA', payload });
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
      sendResponse({ ok: true, payload: extractPageMetadata() });
    })();
    return true;
  });

  reportMetadata();
})();
