'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const {
  extractFromUrl,
  extractIeeeMetadataFromText,
} = require('../shared/extract-utils.js');

test('extractFromUrl recognizes IEEE Xplore document and stamp URLs', () => {
  assert.deepEqual(extractFromUrl('https://ieeexplore.ieee.org/document/10123456'), {
    isAcademicUrl: true,
    doi: null,
    arxiv_id: null,
    ieee_id: '10123456',
  });

  assert.deepEqual(extractFromUrl('https://ieeexplore.ieee.org/document/10123456/citations'), {
    isAcademicUrl: true,
    doi: null,
    arxiv_id: null,
    ieee_id: '10123456',
  });

  assert.deepEqual(extractFromUrl('https://ieeexplore.ieee.org/abstract/document/9876543/'), {
    isAcademicUrl: true,
    doi: null,
    arxiv_id: null,
    ieee_id: '9876543',
  });

  assert.deepEqual(
    extractFromUrl('https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber=10222333'),
    {
      isAcademicUrl: true,
      doi: null,
      arxiv_id: null,
      ieee_id: '10222333',
    }
  );
});

test('extractFromUrl rejects non-paper IEEE Xplore URLs', () => {
  const empty = { isAcademicUrl: false, doi: null, arxiv_id: null, ieee_id: null };
  assert.deepEqual(extractFromUrl('https://ieeexplore.ieee.org/Xplore/home.jsp'), empty);
  assert.deepEqual(
    extractFromUrl('https://ieeexplore.ieee.org/search/searchresult.jsp?queryText=llm'),
    empty
  );
  assert.deepEqual(extractFromUrl('https://ieeexplore.ieee.org/stamp/stamp.jsp'), empty);
  assert.deepEqual(
    extractFromUrl('https://ieeexplore.ieee.org/stamp/stamp.jsp?arnumber=not-a-number'),
    empty
  );
});

test('extractFromUrl preserves arXiv, PubMed, DOI, and localhost behavior', () => {
  assert.deepEqual(extractFromUrl('https://arxiv.org/abs/2401.12345v2'), {
    isAcademicUrl: true,
    doi: null,
    arxiv_id: '2401.12345',
    ieee_id: null,
  });

  assert.deepEqual(extractFromUrl('https://pubmed.ncbi.nlm.nih.gov/38123456/'), {
    isAcademicUrl: true,
    doi: null,
    arxiv_id: null,
    ieee_id: null,
  });

  assert.deepEqual(extractFromUrl('https://doi.org/10.1109/TPAMI.2024.1234567'), {
    isAcademicUrl: true,
    doi: '10.1109/tpami.2024.1234567',
    arxiv_id: null,
    ieee_id: null,
  });

  assert.deepEqual(extractFromUrl('https://dl.acm.org/doi/abs/10.1145/1234567.1234568'), {
    isAcademicUrl: true,
    doi: '10.1145/1234567.1234568',
    arxiv_id: null,
    ieee_id: null,
  });

  assert.deepEqual(extractFromUrl('http://localhost:4200/document/10123456'), {
    isAcademicUrl: false,
    doi: null,
    arxiv_id: null,
    ieee_id: null,
  });
});

test('extractIeeeMetadataFromText parses nested JSON with escaped quotes and prefers clean title', () => {
  const script = `
    window.xplGlobal = window.xplGlobal || {};
    xplGlobal.document.metadata={"articleNumber":"10123456","doi":"10.1109/TEST.2024.1234567","nested":{"note":"brace } and \\"quote\\" here"},"title":"A <i>Novel</i> Method for CO<sub>2</sub>","formulaStrippedArticleTitle":"A Novel Method for CO2"};
    xplGlobal.init();
  `;

  assert.deepEqual(extractIeeeMetadataFromText(script, '10123456'), {
    found: true,
    doi: '10.1109/test.2024.1234567',
    title: 'A Novel Method for CO2',
    articleNumber: '10123456',
  });
});

test('extractIeeeMetadataFromText strips HTML tags when falling back to title', () => {
  const script =
    'xplGlobal.document.metadata={"articleNumber":"555","doi":"https://doi.org/10.1109/ABC.1","title":"Deep <b>Learning</b> for {Graphs}"};';

  assert.deepEqual(extractIeeeMetadataFromText(script, '555'), {
    found: true,
    doi: '10.1109/abc.1',
    title: 'Deep Learning for {Graphs}',
    articleNumber: '555',
  });
});

test('extractIeeeMetadataFromText rejects stale articleNumber mismatches and skips to matching entry', () => {
  const staleOnly =
    'xplGlobal.document.metadata={"articleNumber":"11111111","doi":"10.1109/OLD.1","title":"Old Paper"};';
  assert.deepEqual(extractIeeeMetadataFromText(staleOnly, '22222222'), {
    found: false,
    doi: null,
    title: null,
    articleNumber: null,
  });

  const staleThenFresh = `
    xplGlobal.document.metadata={"articleNumber":"11111111","doi":"10.1109/OLD.1","title":"Old Paper"};
    xplGlobal.document.metadata={"articleNumber":"22222222","doi":"10.1109/NEW.2","displayDocTitle":"Fresh <i>Paper</i>"};
  `;
  assert.deepEqual(extractIeeeMetadataFromText(staleThenFresh, '22222222'), {
    found: true,
    doi: '10.1109/new.2',
    title: 'Fresh Paper',
    articleNumber: '22222222',
  });
});

test('extractIeeeMetadataFromText handles missing or malformed JSON safely', () => {
  const empty = { found: false, doi: null, title: null, articleNumber: null };
  assert.deepEqual(extractIeeeMetadataFromText('', '10123456'), empty);
  assert.deepEqual(
    extractIeeeMetadataFromText('xplGlobal.document.metadata={not valid json};', '10123456'),
    empty
  );
  assert.deepEqual(
    extractIeeeMetadataFromText('xplGlobal.document.metadata={"unterminated": true', '10123456'),
    empty
  );
});
