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

export interface ClaimCheckExcerpt {
  quote: string;
  page: string | null;
  section: string;
  source: 'full-text' | 'my-notes';
  relevance_note: string;
}

export interface ClaimCheckPaperResult {
  key: string;
  citekey: string;
  title: string;
  authors: string[];
  year: number | null;
  has_notes: boolean;
  pdf_truncated: boolean;
  rating: number;
  rating_label: string;
  reasoning: string;
  excerpts: ClaimCheckExcerpt[];
}

export interface ClaimCheckResponse {
  claim: string;
  papers_checked: number;
  not_found: string[];
  unread_rejected: string[];
  skipped_no_pdf: string[];
  warnings: string[];
  results: ClaimCheckPaperResult[];
}

export interface QuestionSpec {
  id?: string | null;
  question: string;
  options: string[];
  allow_other: boolean;
  multi_select: boolean;
  guidance: string;
}

export interface QuestionAnswer {
  question_id: string;
  question: string;
  answer: string;
  selected_options: string[];
  status: 'found' | 'partial' | 'not_reported';
  quote: string | null;
  page: string | null;
  source: 'full-text' | 'my-notes' | 'abstract';
}

export interface QaPresetItem {
  id: string;
  name: string;
  description: string;
  questions: QuestionSpec[];
}

export interface QaPresetListResponse {
  presets: QaPresetItem[];
  updated_at: string;
}

export interface PaperAskResponse {
  key: string | null;
  citekey: string;
  title: string;
  evidence_source: 'full-text' | 'my-notes' | 'abstract';
  pdf_truncated: boolean;
  warnings: string[];
  answers: QuestionAnswer[];
}

export type ScopingGroupFilter =
  'all' | 'related' | 'uncertain' | 'unrelated' | 'relevant_and_uncertain';

export type ScopingDecision = 'pending' | 'include' | 'exclude' | 'maybe';
export type ScopingExportDecision = 'include' | 'exclude' | 'maybe' | 'no_abstract';

export interface ScopingImportStats {
  total_parsed: number;
  duplicates_removed: number;
  eligible_count: number;
  no_abstract_count: number;
}

export interface ScopingProgressCounts {
  total_items: number;
  eligible: number;
  no_abstract: number;
  pending: number;
  include: number;
  exclude: number;
  maybe: number;
  related: number;
  uncertain: number;
  unrelated: number;
  unscreened: number;
  qa_done: number;
  qa_running: number;
  qa_failed: number;
}

export interface ScopingSessionSummary {
  id: string;
  name: string;
  source_filename: string;
  source_format: 'ris' | 'bib';
  created_at: string;
  updated_at: string;
  screening_query: string;
  screening_status: 'idle' | 'running' | 'done' | 'failed';
  screening_done: number;
  screening_total: number;
  screening_error: string | null;
  questions: QuestionSpec[];
  questions_hash: string;
  lookahead: number;
  import_stats: ScopingImportStats;
  counts: ScopingProgressCounts;
}

export interface ScopingItem {
  id: number;
  session_id: string;
  record_index: number;
  doi: string | null;
  title: string;
  authors: string[];
  year: number | null;
  abstract: string;
  source_format: 'ris' | 'bib';
  is_no_abstract: boolean;
  screening_group: 'related' | 'uncertain' | 'unrelated' | null;
  qa_status: 'pending' | 'running' | 'done' | 'failed' | 'no_abstract';
  qa_stale: boolean;
  qa_answers: QuestionAnswer[];
  qa_error: string | null;
  user_decision: ScopingDecision;
  user_answers: Record<string, string>;
  user_note: string;
  decided_at: string | null;
}

export interface ScopingScreenStartResponse {
  session_id: string;
  screening_status: 'running' | 'done';
  screening_total: number;
}

export interface ScopingQueueResponse {
  session: ScopingSessionSummary;
  items: ScopingItem[];
  prefetched_started: number;
}

export interface ScopingDecideResponse {
  item: ScopingItem;
  next_item: ScopingItem | null;
  prefetched_started: number;
  counts: ScopingProgressCounts;
}

export type BatchAnalyzeState =
  'idle' | 'preparing' | 'running' | 'cancelling' | 'completed' | 'cancelled' | 'failed';

export interface BatchAnalyzeErrorItem {
  key: string;
  citekey: string;
  title: string;
  error: string;
}

export interface BatchAnalyzeStatus {
  status: BatchAnalyzeState;
  job_id: string | null;
  force: boolean;
  max_workers: number;
  total: number;
  processed: number;
  analyzed: number;
  skipped: number;
  failed: number;
  active_papers: string[];
  last_completed: string | null;
  errors: BatchAnalyzeErrorItem[];
  warning: string | null;
  started_at: string | null;
  finished_at: string | null;
}
