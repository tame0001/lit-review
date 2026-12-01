(function (root) {
  'use strict';

  const DOI_URL_PREFIX_RE = /^https?:\/\/(?:dx\.)?doi\.org\//i;
  const DOI_SCHEME_PREFIX_RE = /^doi:\s*/i;
  const DOI_VALID_RE = /^10\.\d{4,9}\/\S+$/;
  const DOI_IN_TEXT_RE = /10\.\d{4,9}\/[^\s"'<>?#]+/;

  const ARXIV_URL_PREFIX_RE = /^https?:\/\/(?:[\w-]+\.)?arxiv\.org\/(?:abs|pdf)\//i;
  const ARXIV_SCHEME_PREFIX_RE = /^arxiv:\s*/i;
  const ARXIV_VERSION_RE = /v\d+$/i;
  const ARXIV_NEW_RE = /^\d{4}\.\d{4,5}$/;
  const ARXIV_OLD_RE = /^[a-z-]+(?:\.[a-z-]+)?\/\d{7}$/;

  const PUBLISHER_DOI_PATH_RE =
    /\/(?:doi\/(?:(?:abs|full|pdf|epdf|pdfdirect|book|citedby)\/)?|article\/|chapter\/|content\/)(10\.\d{4,9}\/[^\s?#]+)/i;
  const TRAILING_PUBLISHER_SUFFIX_RE = /\/(?:full|pdf|abstract|epdf|meta)$/i;
  const PUBMED_PATH_RE = /^\/\d+\/?$/;

  function safeDecode(value) {
    try {
      return decodeURIComponent(value);
    } catch {
      return value;
    }
  }

  function countChar(str, ch) {
    let count = 0;
    for (let i = 0; i < str.length; i += 1) {
      if (str[i] === ch) count += 1;
    }
    return count;
  }

  function normalizeDoi(raw) {
    if (!raw || typeof raw !== 'string') return null;
    let cleaned = safeDecode(raw).trim();
    cleaned = cleaned.replace(DOI_URL_PREFIX_RE, '');
    cleaned = cleaned.replace(DOI_SCHEME_PREFIX_RE, '').trim().toLowerCase();
    cleaned = cleaned.replace(/[.,;:]+$/, '');
    while (cleaned.endsWith(')') && countChar(cleaned, ')') > countChar(cleaned, '(')) {
      cleaned = cleaned.slice(0, -1).replace(/[.,;:]+$/, '');
    }
    return DOI_VALID_RE.test(cleaned) ? cleaned : null;
  }

  function extractDoiFromText(text) {
    if (!text || typeof text !== 'string') return null;
    const match = safeDecode(text).match(DOI_IN_TEXT_RE);
    return match ? normalizeDoi(match[0]) : null;
  }

  function normalizeArxivId(raw) {
    if (!raw || typeof raw !== 'string') return null;
    let cleaned = raw.trim();
    cleaned = cleaned.replace(ARXIV_URL_PREFIX_RE, '');
    cleaned = cleaned.replace(ARXIV_SCHEME_PREFIX_RE, '').trim();
    if (cleaned.toLowerCase().endsWith('.pdf')) {
      cleaned = cleaned.slice(0, -4);
    }
    cleaned = cleaned.replace(ARXIV_VERSION_RE, '').toLowerCase();
    if (ARXIV_NEW_RE.test(cleaned) || ARXIV_OLD_RE.test(cleaned)) {
      return cleaned;
    }
    return null;
  }

  function isLocalhostUrl(rawUrl) {
    if (!rawUrl || typeof rawUrl !== 'string') return true;
    try {
      const parsed = new URL(rawUrl);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return true;
      }
      const host = parsed.hostname.toLowerCase();
      return (
        host === 'localhost' ||
        host.endsWith('.localhost') ||
        host === '127.0.0.1' ||
        host === '[::1]'
      );
    } catch {
      return true;
    }
  }

  function extractFromUrl(rawUrl) {
    const empty = { isAcademicUrl: false, doi: null, arxiv_id: null };
    if (!rawUrl || typeof rawUrl !== 'string' || isLocalhostUrl(rawUrl)) {
      return empty;
    }

    let parsed;
    try {
      parsed = new URL(rawUrl);
    } catch {
      return empty;
    }

    const host = parsed.hostname.toLowerCase();
    const pathname = parsed.pathname || '';

    if (host === 'doi.org' || host === 'dx.doi.org') {
      const doi = normalizeDoi(pathname.replace(/^\/+/, ''));
      return { isAcademicUrl: Boolean(doi), doi, arxiv_id: null };
    }

    if (host === 'arxiv.org' || host.endsWith('.arxiv.org')) {
      const arxivMatch = pathname.match(/^\/(?:abs|pdf)\/(.+)$/i);
      if (arxivMatch) {
        const arxivId = normalizeArxivId(arxivMatch[1]);
        return { isAcademicUrl: Boolean(arxivId), doi: null, arxiv_id: arxivId };
      }
      return empty;
    }

    if (host === 'pubmed.ncbi.nlm.nih.gov' && PUBMED_PATH_RE.test(pathname)) {
      return { isAcademicUrl: true, doi: null, arxiv_id: null };
    }

    const pubMatch = pathname.match(PUBLISHER_DOI_PATH_RE);
    if (pubMatch) {
      const candidate = pubMatch[1].replace(TRAILING_PUBLISHER_SUFFIX_RE, '');
      const doi = normalizeDoi(candidate);
      if (doi) {
        return { isAcademicUrl: true, doi, arxiv_id: null };
      }
    }

    return empty;
  }

  const api = {
    normalizeDoi,
    extractDoiFromText,
    normalizeArxivId,
    isLocalhostUrl,
    extractFromUrl,
  };

  root.LitReviewExtract = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : self);
