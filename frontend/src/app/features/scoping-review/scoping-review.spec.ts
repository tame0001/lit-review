import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { ScopingItem, ScopingSessionSummary } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { ScopingReview } from './scoping-review';

describe('ScopingReview', () => {
  const sampleSession: ScopingSessionSummary = {
    id: 'sess1',
    name: 'UAV Scoping',
    source_filename: 'uav.ris',
    source_format: 'ris',
    created_at: '2026-12-20T00:00:00Z',
    updated_at: '2026-12-20T00:00:00Z',
    screening_query: 'UAV nitrogen',
    screening_status: 'idle',
    screening_done: 0,
    screening_total: 2,
    screening_error: null,
    questions: [
      {
        id: 'q1',
        question: 'What is the study type?',
        options: ['Empirical', 'Review'],
        allow_other: true,
        multi_select: false,
        guidance: '',
      },
    ],
    questions_hash: 'hash1',
    lookahead: 3,
    import_stats: {
      total_parsed: 3,
      duplicates_removed: 1,
      eligible_count: 2,
      no_abstract_count: 0,
    },
    counts: {
      total_items: 2,
      eligible: 2,
      no_abstract: 0,
      pending: 2,
      include: 0,
      exclude: 0,
      maybe: 0,
      related: 0,
      uncertain: 0,
      unrelated: 0,
      unscreened: 2,
      qa_done: 1,
      qa_running: 0,
      qa_failed: 0,
    },
  };

  const item1: ScopingItem = {
    id: 10,
    session_id: 'sess1',
    record_index: 1,
    doi: '10.1000/one',
    title: 'First Scoping Paper',
    authors: ['Smith, A.'],
    year: 2025,
    abstract: 'This empirical study tests UAV nitrogen sensing.',
    source_format: 'ris',
    is_no_abstract: false,
    screening_group: null,
    qa_status: 'done',
    qa_stale: false,
    qa_answers: [
      {
        question_id: 'q1',
        question: 'What is the study type?',
        answer: 'Empirical',
        selected_options: ['Empirical'],
        status: 'found',
        quote: 'This empirical study tests UAV nitrogen sensing.',
        page: null,
        source: 'abstract',
      },
    ],
    qa_error: null,
    user_decision: 'pending',
    user_answers: {},
    user_note: '',
    decided_at: null,
  };

  const item2: ScopingItem = {
    ...item1,
    id: 11,
    record_index: 2,
    title: 'Second Scoping Paper',
    qa_status: 'done',
    qa_answers: [],
  };

  it('loads sessions, renders active item, saves overrides on decide, triggers Stage A, and exposes export URLs', async () => {
    const apiMock = {
      listScopingSessions: vi.fn().mockReturnValue(of([sampleSession])),
      getQaPresets: vi.fn().mockReturnValue(of({ presets: [], updated_at: '' })),
      createScopingSession: vi.fn().mockReturnValue(of(sampleSession)),
      updateScopingSession: vi.fn().mockReturnValue(of(sampleSession)),
      deleteScopingSession: vi.fn().mockReturnValue(of(undefined)),
      startScopingScreen: vi
        .fn()
        .mockReturnValue(
          of({ session_id: 'sess1', screening_status: 'running', screening_total: 2 }),
        ),
      getScopingQueue: vi
        .fn()
        .mockReturnValue(
          of({ session: sampleSession, items: [item1, item2], prefetched_started: 0 }),
        ),
      decideScopingItem: vi.fn().mockReturnValue(
        of({
          item: { ...item1, user_decision: 'include' },
          next_item: item2,
          prefetched_started: 1,
          counts: { ...sampleSession.counts, pending: 1, include: 1 },
        }),
      ),
      rerunScopingItem: vi.fn().mockReturnValue(of({ ...item1, qa_status: 'running' })),
      scopingCsvExportUrl: vi.fn((id: string) => `/api/scoping/sessions/${id}/export/csv`),
      scopingRisExportUrl: vi.fn(
        (id: string, d: string) => `/api/scoping/sessions/${id}/export/ris?decision=${d}`,
      ),
    };

    await TestBed.configureTestingModule({
      imports: [ScopingReview],
      providers: [{ provide: ApiClient, useValue: apiMock }],
    }).compileComponents();

    const fixture = TestBed.createComponent(ScopingReview);
    const component = fixture.componentInstance;
    fixture.detectChanges();

    expect(apiMock.listScopingSessions).toHaveBeenCalledTimes(1);
    expect(apiMock.getScopingQueue).toHaveBeenCalledWith('sess1', {
      group: 'all',
      decision: 'pending',
      include_no_abstract: false,
      limit: 12,
    });

    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('First Scoping Paper');
    expect(text).toContain('This empirical study tests UAV nitrogen sensing.');

    expect(component.csvExportUrl()).toBe('/api/scoping/sessions/sess1/export/csv');
    expect(component.risExportUrl('include')).toBe(
      '/api/scoping/sessions/sess1/export/ris?decision=include',
    );
    expect(component.risExportUrl('exclude')).toBe(
      '/api/scoping/sessions/sess1/export/ris?decision=exclude',
    );

    // Edit answer + note and click Include
    component.answerDrafts.set({ q1: 'Field Experiment (edited)' });
    component.noteControl.setValue('Strong relevance');
    component.decideActiveItem('include');
    fixture.detectChanges();

    expect(apiMock.decideScopingItem).toHaveBeenCalledWith('sess1', 10, {
      decision: 'include',
      user_answers: { q1: 'Field Experiment (edited)' },
      user_note: 'Strong relevance',
      group: 'all',
    });

    // Stage A coarse screening trigger
    component.screenQueryControl.setValue('UAV nitrogen');
    component.runCoarseScreen();
    expect(apiMock.startScopingScreen).toHaveBeenCalledWith('sess1', 'UAV nitrogen');
  });

  it('submits base64 content when creating a session', async () => {
    const apiMock = {
      listScopingSessions: vi.fn().mockReturnValue(of([])),
      getQaPresets: vi.fn().mockReturnValue(of({ presets: [], updated_at: '' })),
      createScopingSession: vi.fn().mockReturnValue(of(sampleSession)),
      getScopingQueue: vi
        .fn()
        .mockReturnValue(of({ session: sampleSession, items: [], prefetched_started: 0 })),
      scopingCsvExportUrl: vi.fn(() => '/api/scoping/sessions/sess1/export/csv'),
      scopingRisExportUrl: vi.fn(() => '/api/scoping/sessions/sess1/export/ris?decision=include'),
    };

    await TestBed.configureTestingModule({
      imports: [ScopingReview],
      providers: [{ provide: ApiClient, useValue: apiMock }],
    }).compileComponents();

    const fixture = TestBed.createComponent(ScopingReview);
    const component = fixture.componentInstance;
    fixture.detectChanges();

    const findCreateButton = () =>
      Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('button')).find((btn) =>
        btn.textContent?.includes('Create Session'),
      );

    expect(component.canCreateSession()).toBe(false);
    expect(findCreateButton()?.disabled).toBe(true);

    component.newNameControl.setValue('My Review');
    fixture.detectChanges();
    expect(component.canCreateSession()).toBe(false);
    expect(findCreateButton()?.disabled).toBe(true);

    component.newNameControl.setValue('');
    component.selectedFileName.set('refs.ris');
    component.selectedFileBase64.set('VFkgIC0gSk9VUg==');
    fixture.detectChanges();
    expect(component.canCreateSession()).toBe(false);
    expect(findCreateButton()?.disabled).toBe(true);

    component.newNameControl.setValue('My Review');
    component.newLookaheadControl.setValue(4);
    fixture.detectChanges();
    expect(component.canCreateSession()).toBe(true);
    expect(findCreateButton()?.disabled).toBe(false);

    component.createSession();

    expect(apiMock.createScopingSession).toHaveBeenCalledWith({
      name: 'My Review',
      filename: 'refs.ris',
      content_base64: 'VFkgIC0gSk9VUg==',
      screening_query: '',
      questions: [],
      lookahead: 4,
    });
  });
});
