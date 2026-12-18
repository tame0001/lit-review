export interface PaperSummary {
  key: string;
  version: number | null;
  citekey: string;
  title: string;
  authors: string[];
  author_short: string | null;
  year: number | null;
  doi: string | null;
  publication: string | null;
  tags: string[];
  collections: string[];
  has_obsidian_note: boolean;
  status: 'read' | 'unread' | string;
  relevance_score: number;
  priority_score: number;
  manual_bonus: number;
  llm_analyzed: boolean;
  llm_analyzed_at: string | null;
  llm_source: 'full-text' | 'abstract' | 'neither' | string;
  scite_total_citations: number;
}

export interface CollectionItem {
  key: string;
  name: string;
  parent_key: string | null;
}

export interface HealthStatus {
  status: string;
  zotero_mode: string;
  zotero_local_available: boolean;
  obsidian_vault_exists: boolean;
  obsidian_vault_path: string;
}

export interface SyncAllResponse {
  previous_version: number | null;
  new_version: number;
  changed_raw_items: number;
  affected_papers: number;
  deleted_papers?: number;
  errors?: { key: string; error: string }[];
}

export interface BonusUpdateResponse {
  citekey: string;
  manual_bonus: number;
  priority_score: number;
}

export interface StatusUpdateResponse {
  citekey: string;
  status: 'read' | 'unread';
}

export interface PaperDetailResponse {
  citekey: string;
  zotero_key: string | null;
  metadata: Record<string, unknown>;
  content: string;
  path: string;
}

export interface ResearchFocusItem {
  id: string;
  title: string;
  description: string;
  active: boolean;
}

export interface ResearchFocusListResponse {
  focuses: ResearchFocusItem[];
  updated_at: string;
}

export interface SyncPaperResult {
  key: string;
  citekey: string;
  status: string;
  highlights: number;
  path: string | null;
}

export interface AnalyzePaperResult {
  key: string;
  citekey: string;
  status: string;
  priority_score: number;
  llm_source: string;
  path: string | null;
}

export interface CitationCandidate {
  key: string;
  citekey: string;
  title: string;
  authors: string[];
  year: number | null;
  priority_score: number;
  has_notes: boolean;
  score: number;
  rationale: string;
}

export interface CitationScreenResponse {
  claim: string;
  papers_screened: number;
  batches_run: number;
  candidates: CitationCandidate[];
  warnings?: string[];
}

export interface CitationQuote {
  quote: string;
  page: string | null;
  source: 'my-notes' | 'full-text' | 'abstract';
}

export interface CitationVerifiedPaper {
  key: string;
  citekey: string;
  title: string;
  authors: string[];
  year: number | null;
  has_notes: boolean;
  evidence_source: 'full-text' | 'my-notes' | 'abstract' | 'neither';
  stance: 'supporting' | 'contrasting' | 'context' | 'weak';
  score: number;
  context_summary: string;
  quotes: CitationQuote[];
}

export interface CitationVerifyResponse {
  claim: string;
  papers_verified: number;
  not_found: string[];
  results: CitationVerifiedPaper[];
  warnings?: string[];
}
