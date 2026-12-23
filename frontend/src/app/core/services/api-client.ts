import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { Observable, tap } from 'rxjs';
import {
  AnalyzePaperResult,
  BatchAnalyzeStatus,
  BonusUpdateResponse,
  CitationScreenResponse,
  CitationVerifyResponse,
  ClaimCheckResponse,
  CollectionItem,
  HealthStatus,
  PaperAskResponse,
  PaperDetailResponse,
  PaperSummary,
  QaPresetListResponse,
  QuestionSpec,
  ResearchFocusListResponse,
  ScopingDecideResponse,
  ScopingDecision,
  ScopingExportDecision,
  ScopingGroupFilter,
  ScopingItem,
  ScopingQueueResponse,
  ScopingScreenStartResponse,
  ScopingSessionSummary,
  StatusUpdateResponse,
  SyncAllResponse,
  SyncPaperResult,
} from '../models/paper.model';

@Injectable({ providedIn: 'root' })
export class ApiClient {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = '/api';

  readonly syncVersion = signal(0);

  getHealth(): Observable<HealthStatus> {
    return this.http.get<HealthStatus>(`${this.baseUrl}/health`);
  }

  getCollections(): Observable<CollectionItem[]> {
    return this.http.get<CollectionItem[]>(`${this.baseUrl}/papers/collections`);
  }

  getPapers(filters?: {
    collectionKey?: string;
    tag?: string;
    status?: string;
    limit?: number;
  }): Observable<PaperSummary[]> {
    let params = new HttpParams().set('limit', String(filters?.limit ?? 2000));
    if (filters?.collectionKey) {
      params = params.set('collection_key', filters.collectionKey);
    }
    if (filters?.tag) {
      params = params.set('tag', filters.tag);
    }
    if (filters?.status) {
      params = params.set('status', filters.status);
    }
    return this.http.get<PaperSummary[]>(`${this.baseUrl}/papers`, { params });
  }

  updateManualBonus(citekey: string, manualBonus: number): Observable<BonusUpdateResponse> {
    return this.http.patch<BonusUpdateResponse>(`${this.baseUrl}/papers/${citekey}/bonus`, {
      manual_bonus: manualBonus,
    });
  }

  updatePaperStatus(citekey: string, status: 'read' | 'unread'): Observable<StatusUpdateResponse> {
    return this.http.patch<StatusUpdateResponse>(`${this.baseUrl}/papers/${citekey}/status`, {
      status,
    });
  }

  notifyDataChanged(): void {
    this.syncVersion.update((v) => v + 1);
  }

  syncAll(forceFull = false): Observable<SyncAllResponse> {
    return this.http
      .post<SyncAllResponse>(`${this.baseUrl}/sync`, null, {
        params: new HttpParams().set('force_full', String(forceFull)),
      })
      .pipe(tap(() => this.notifyDataChanged()));
  }

  startBatchAnalyze(force = false, maxWorkers = 5): Observable<BatchAnalyzeStatus> {
    return this.http.post<BatchAnalyzeStatus>(`${this.baseUrl}/sync/analyze`, {
      force,
      max_workers: maxWorkers,
    });
  }

  getBatchAnalyzeStatus(): Observable<BatchAnalyzeStatus> {
    return this.http.get<BatchAnalyzeStatus>(`${this.baseUrl}/sync/analyze/status`);
  }

  cancelBatchAnalyze(): Observable<BatchAnalyzeStatus> {
    return this.http.post<BatchAnalyzeStatus>(`${this.baseUrl}/sync/analyze/cancel`, {});
  }

  getResearchFocuses(activeOnly = false): Observable<ResearchFocusListResponse> {
    return this.http.get<ResearchFocusListResponse>(`${this.baseUrl}/config/research-focuses`, {
      params: new HttpParams().set('active_only', String(activeOnly)),
    });
  }

  addResearchFocus(title: string, description = ''): Observable<ResearchFocusListResponse> {
    return this.http.post<ResearchFocusListResponse>(`${this.baseUrl}/config/research-focuses`, {
      title,
      description,
    });
  }

  deleteResearchFocus(focusId: string): Observable<ResearchFocusListResponse> {
    return this.http.delete<ResearchFocusListResponse>(
      `${this.baseUrl}/config/research-focuses/${encodeURIComponent(focusId)}`,
    );
  }

  setResearchFocusActive(focusId: string, active: boolean): Observable<ResearchFocusListResponse> {
    return this.http.patch<ResearchFocusListResponse>(
      `${this.baseUrl}/config/research-focuses/${encodeURIComponent(focusId)}`,
      { active },
    );
  }

  getPaperDetail(citekey: string): Observable<PaperDetailResponse> {
    return this.http.get<PaperDetailResponse>(`${this.baseUrl}/papers/${citekey}`);
  }

  syncPaper(itemKey: string, force = false): Observable<SyncPaperResult> {
    return this.http.post<SyncPaperResult>(`${this.baseUrl}/sync/${itemKey}`, null, {
      params: new HttpParams().set('force', String(force)),
    });
  }

  analyzePaper(itemKey: string, force = false): Observable<AnalyzePaperResult> {
    return this.http.post<AnalyzePaperResult>(`${this.baseUrl}/sync/${itemKey}/analyze`, null, {
      params: new HttpParams().set('force', String(force)),
    });
  }

  screenCitations(claim: string, maxCandidates = 20): Observable<CitationScreenResponse> {
    return this.http.post<CitationScreenResponse>(`${this.baseUrl}/citations/screen`, {
      claim,
      max_candidates: maxCandidates,
    });
  }

  verifyCitations(claim: string, paperKeys: string[]): Observable<CitationVerifyResponse> {
    return this.http.post<CitationVerifyResponse>(`${this.baseUrl}/citations/verify`, {
      claim,
      paper_keys: paperKeys,
    });
  }

  checkClaim(claim: string, paperKeys: string[]): Observable<ClaimCheckResponse> {
    return this.http.post<ClaimCheckResponse>(`${this.baseUrl}/citations/check`, {
      claim,
      paper_keys: paperKeys,
    });
  }

  getQaPresets(): Observable<QaPresetListResponse> {
    return this.http.get<QaPresetListResponse>(`${this.baseUrl}/config/qa-presets`);
  }

  upsertQaPreset(
    name: string,
    description: string,
    questions: QuestionSpec[],
  ): Observable<QaPresetListResponse> {
    return this.http.post<QaPresetListResponse>(`${this.baseUrl}/config/qa-presets`, {
      name,
      description,
      questions,
    });
  }

  deleteQaPreset(presetId: string): Observable<QaPresetListResponse> {
    return this.http.delete<QaPresetListResponse>(
      `${this.baseUrl}/config/qa-presets/${encodeURIComponent(presetId)}`,
    );
  }

  askPaper(citekey: string, questions: QuestionSpec[]): Observable<PaperAskResponse> {
    return this.http.post<PaperAskResponse>(
      `${this.baseUrl}/papers/${encodeURIComponent(citekey)}/ask`,
      { questions },
    );
  }

  listScopingSessions(): Observable<ScopingSessionSummary[]> {
    return this.http.get<ScopingSessionSummary[]>(`${this.baseUrl}/scoping/sessions`);
  }

  createScopingSession(payload: {
    name: string;
    filename: string;
    content?: string;
    content_base64?: string;
    screening_query?: string;
    questions?: QuestionSpec[];
    lookahead?: number;
  }): Observable<ScopingSessionSummary> {
    return this.http.post<ScopingSessionSummary>(`${this.baseUrl}/scoping/sessions`, payload);
  }

  updateScopingSession(
    sessionId: string,
    patch: {
      name?: string;
      screening_query?: string;
      questions?: QuestionSpec[];
      lookahead?: number;
    },
  ): Observable<ScopingSessionSummary> {
    return this.http.patch<ScopingSessionSummary>(
      `${this.baseUrl}/scoping/sessions/${encodeURIComponent(sessionId)}`,
      patch,
    );
  }

  deleteScopingSession(sessionId: string): Observable<void> {
    return this.http.delete<void>(
      `${this.baseUrl}/scoping/sessions/${encodeURIComponent(sessionId)}`,
    );
  }

  startScopingScreen(sessionId: string, query?: string): Observable<ScopingScreenStartResponse> {
    return this.http.post<ScopingScreenStartResponse>(
      `${this.baseUrl}/scoping/sessions/${encodeURIComponent(sessionId)}/screen`,
      { query },
    );
  }

  getScopingQueue(
    sessionId: string,
    opts?: {
      group?: ScopingGroupFilter;
      decision?: ScopingDecision | 'all';
      include_no_abstract?: boolean;
      limit?: number;
    },
  ): Observable<ScopingQueueResponse> {
    let params = new HttpParams().set('limit', String(opts?.limit ?? 10));
    if (opts?.group) params = params.set('group', opts.group);
    if (opts?.decision) params = params.set('decision', opts.decision);
    if (opts?.include_no_abstract !== undefined) {
      params = params.set('include_no_abstract', String(opts.include_no_abstract));
    }
    return this.http.get<ScopingQueueResponse>(
      `${this.baseUrl}/scoping/sessions/${encodeURIComponent(sessionId)}/queue`,
      { params },
    );
  }

  decideScopingItem(
    sessionId: string,
    itemId: number,
    payload: {
      decision: ScopingDecision;
      user_answers?: Record<string, string>;
      user_note?: string;
      group?: ScopingGroupFilter;
    },
  ): Observable<ScopingDecideResponse> {
    return this.http.post<ScopingDecideResponse>(
      `${this.baseUrl}/scoping/sessions/${encodeURIComponent(sessionId)}/items/${itemId}/decide`,
      payload,
    );
  }

  rerunScopingItem(sessionId: string, itemId: number): Observable<ScopingItem> {
    return this.http.post<ScopingItem>(
      `${this.baseUrl}/scoping/sessions/${encodeURIComponent(sessionId)}/items/${itemId}/rerun`,
      {},
    );
  }

  scopingCsvExportUrl(sessionId: string): string {
    return `${this.baseUrl}/scoping/sessions/${encodeURIComponent(sessionId)}/export/csv`;
  }

  scopingRisExportUrl(sessionId: string, decision: ScopingExportDecision): string {
    return `${this.baseUrl}/scoping/sessions/${encodeURIComponent(sessionId)}/export/ris?decision=${encodeURIComponent(decision)}`;
  }
}
