import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { Observable, tap } from 'rxjs';
import {
  AnalyzePaperResult,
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

  syncAll(forceFull = false): Observable<SyncAllResponse> {
    return this.http
      .post<SyncAllResponse>(`${this.baseUrl}/sync`, null, {
        params: new HttpParams().set('force_full', String(forceFull)),
      })
      .pipe(tap(() => this.syncVersion.update((v) => v + 1)));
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
}
