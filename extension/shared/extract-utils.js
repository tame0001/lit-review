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
  const IEEE_DOC_PATH_RE = /^\/(?:abstract\/)?document\/(\d+)(?:\/|$)/i;
  const IEEE_STAMP_PATH_RE = /^\/stamp\/stamp\.jsp$/i;
  const IEEE_METADATA_MARKER_RE = /xplGlobal\.document\.metadata\s*=\s*\{/g;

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

  function stripHtmlTags(raw) {
    if (typeof raw !== 'string') return null;
    const cleaned = raw.replace(/<[^>]*>/g, '').replace(/\s+/g, ' ').trim();
    return cleaned || null;
  }

  function extractBalancedJsonObject(text, openBraceIndex) {
    if (text[openBraceIndex] !== '{') return null;
    let depth = 0;
    let inString = false;
    let escaped = false;

    for (let i = openBraceIndex; i < text.length; i += 1) {
      const ch = text[i];
      if (inString) {
        if (escaped) {
          escaped = false;
        } else if (ch === '\\') {
          escaped = true;
        } else if (ch === '"') {
          inString = false;
        }
        continue;
      }

      if (ch === '"') {
        inString = true;
      } else if (ch === '{') {
        depth += 1;
      } else if (ch === '}') {
        depth -= 1;
        if (depth === 0) {
          return text.slice(openBraceIndex, i + 1);
        }
      }
    }

    return null;
  }

  function extractIeeeMetadataFromText(text, expectedDocId = null) {
    const empty = { found: false, doi: null, title: null, articleNumber: null };
    if (!text || typeof text !== 'string') return empty;

    const normalizedExpectedId = expectedDocId != null ? String(expectedDocId).trim() : null;
    IEEE_METADATA_MARKER_RE.lastIndex = 0;
    let match;

    while ((match = IEEE_METADATA_MARKER_RE.exec(text)) !== null) {
      const openBraceIndex = match.index + match[0].length - 1;
      const jsonSlice = extractBalancedJsonObject(text, openBraceIndex);
      if (!jsonSlice) continue;

      let parsed;
      try {
        parsed = JSON.parse(jsonSlice);
      } catch {
        continue;
      }

      if (!parsed || typeof parsed !== 'object') continue;

      const rawArticleNumber = parsed.articleNumber ?? parsed.arnumber;
      const articleNumber =
        rawArticleNumber != null ? String(rawArticleNumber).trim() || null : null;

      if (normalizedExpectedId && articleNumber && articleNumber !== normalizedExpectedId) {
        continue;
      }

      const doi = normalizeDoi(parsed.doi) || extractDoiFromText(parsed.doi) || null;
      const title =
        stripHtmlTags(parsed.formulaStrippedArticleTitle) ||
        stripHtmlTags(parsed.displayDocTitle) ||
        stripHtmlTags(parsed.title) ||
        null;

      return { found: true, doi, title, articleNumber };
    }

    return empty;
  }

  function extractFromUrl(rawUrl) {
    const empty = { isAcademicUrl: false, doi: null, arxiv_id: null, ieee_id: null };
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
      return { isAcademicUrl: Boolean(doi), doi, arxiv_id: null, ieee_id: null };
    }

    if (host === 'arxiv.org' || host.endsWith('.arxiv.org')) {
      const arxivMatch = pathname.match(/^\/(?:abs|pdf)\/(.+)$/i);
      if (arxivMatch) {
        const arxivId = normalizeArxivId(arxivMatch[1]);
        return { isAcademicUrl: Boolean(arxivId), doi: null, arxiv_id: arxivId, ieee_id: null };
      }
      return empty;
    }

    if (host === 'pubmed.ncbi.nlm.nih.gov' && PUBMED_PATH_RE.test(pathname)) {
      return { isAcademicUrl: true, doi: null, arxiv_id: null, ieee_id: null };
    }

    if (host === 'ieeexplore.ieee.org' || host.endsWith('.ieeexplore.ieee.org')) {
      const docMatch = pathname.match(IEEE_DOC_PATH_RE);
      if (docMatch) {
        return { isAcademicUrl: true, doi: null, arxiv_id: null, ieee_id: docMatch[1] };
      }
      if (IEEE_STAMP_PATH_RE.test(pathname)) {
        const arnumber = (parsed.searchParams.get('arnumber') || '').trim();
        if (/^\d+$/.test(arnumber)) {
          return { isAcademicUrl: true, doi: null, arxiv_id: null, ieee_id: arnumber };
        }
      }
      return empty;
    }

    const pubMatch = pathname.match(PUBLISHER_DOI_PATH_RE);
    if (pubMatch) {
      const candidate = pubMatch[1].replace(TRAILING_PUBLISHER_SUFFIX_RE, '');
      const doi = normalizeDoi(candidate);
      if (doi) {
        return { isAcademicUrl: true, doi, arxiv_id: null, ieee_id: null };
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
    extractIeeeMetadataFromText,
  };

  root.LitReviewExtract = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : self);
