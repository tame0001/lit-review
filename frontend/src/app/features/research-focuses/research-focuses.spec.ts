import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { vi } from 'vitest';
import { BatchAnalyzeStatus, PaperSummary, ResearchFocusItem } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { ResearchFocuses } from './research-focuses';

const idleBatchStatus: BatchAnalyzeStatus = {
  status: 'idle',
  job_id: null,
  force: false,
  max_workers: 5,
  total: 0,
  processed: 0,
  analyzed: 0,
  skipped: 0,
  failed: 0,
  active_papers: [],
  last_completed: null,
  errors: [],
  warning: null,
  started_at: null,
  finished_at: null,
};

const samplePapers: PaperSummary[] = [
  {
    key: 'K1',
    version: 1,
    citekey: 'smith2024',
    title: 'Analyzed Paper',
    authors: ['Alice Smith'],
    author_short: 'Smith',
    year: 2024,
    doi: '10.1000/1',
    publication: 'Remote Sensing',
    tags: [],
    collections: [],
    has_obsidian_note: true,
    status: 'unread',
    relevance_score: 40,
    priority_score: 80,
    manual_bonus: 0,
    llm_analyzed: true,
    llm_analyzed_at: '2026-01-01',
    llm_source: 'full-text',
    scite_total_citations: 12,
  },
  {
    key: 'K2',
    version: 1,
    citekey: 'jones2023',
    title: 'Unanalyzed Paper',
    authors: ['Bob Jones'],
    author_short: 'Jones',
    year: 2023,
    doi: '10.1000/2',
    publication: 'Sensors',
    tags: [],
    collections: [],
    has_obsidian_note: false,
    status: 'unread',
    relevance_score: 0,
    priority_score: 10,
    manual_bonus: 0,
    llm_analyzed: false,
    llm_analyzed_at: null,
    llm_source: 'neither',
    scite_total_citations: 2,
  },
];

describe('ResearchFocuses', () => {
  const makeApiMock = (
    initialFocuses: ResearchFocusItem[],
    overrides: Partial<{
      addResearchFocus: ReturnType<typeof vi.fn>;
      setResearchFocusActive: ReturnType<typeof vi.fn>;
      batchStatus: BatchAnalyzeStatus;
      startBatchAnalyze: ReturnType<typeof vi.fn>;
    }> = {},
  ) => ({
    syncVersion: signal(0),
    getResearchFocuses: vi.fn(() => of({ focuses: initialFocuses, updated_at: '2026-01-01' })),
    addResearchFocus:
      overrides.addResearchFocus ??
      vi.fn((title: string, description: string) =>
        of({
          focuses: [...initialFocuses, { id: 'soil-carbon', title, description, active: true }],
          updated_at: '2026-01-02',
        }),
      ),
    setResearchFocusActive:
      overrides.setResearchFocusActive ??
      vi.fn((id: string, active: boolean) =>
        of({
          focuses: initialFocuses.map((f) => (f.id === id ? { ...f, active } : f)),
          updated_at: '2026-01-03',
        }),
      ),
    deleteResearchFocus: vi.fn(),
    getPapers: vi.fn(() => of(samplePapers)),
    getBatchAnalyzeStatus: vi.fn(() => of(overrides.batchStatus ?? idleBatchStatus)),
    startBatchAnalyze:
      overrides.startBatchAnalyze ??
      vi.fn(() =>
        of<BatchAnalyzeStatus>({ ...idleBatchStatus, status: 'preparing', job_id: 'j1' }),
      ),
    cancelBatchAnalyze: vi.fn(() =>
      of<BatchAnalyzeStatus>({ ...idleBatchStatus, status: 'cancelling', job_id: 'j1' }),
    ),
    notifyDataChanged: vi.fn(),
  });

  it('displays focuses, creates one via Reactive Forms, and toggles active state', async () => {
    const initial: ResearchFocusItem[] = [
      { id: 'crop-stress', title: 'Crop Stress', description: 'Heat and drought', active: true },
    ];
    const addResearchFocus = vi.fn((title: string, description: string) =>
      of({
        focuses: [...initial, { id: 'soil-carbon', title, description, active: true }],
        updated_at: '2026-01-02',
      }),
    );
    const setResearchFocusActive = vi.fn((id: string, active: boolean) =>
      of({
        focuses: initial.map((f) => (f.id === id ? { ...f, active } : f)),
        updated_at: '2026-01-03',
      }),
    );

    await TestBed.configureTestingModule({
      imports: [ResearchFocuses],
      providers: [
        {
          provide: ApiClient,
          useValue: makeApiMock(initial, { addResearchFocus, setResearchFocusActive }),
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(ResearchFocuses);
    fixture.detectChanges();
    await fixture.whenStable();

    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('Crop Stress');

    const titleInput = compiled.querySelector('input[formControlName="title"]') as HTMLInputElement;
    titleInput.value = 'Soil Carbon';
    titleInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    const form = compiled.querySelector('form.focus-form') as HTMLFormElement;
    form.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    await fixture.whenStable();

    expect(addResearchFocus).toHaveBeenCalledWith('Soil Carbon', '');

    // Toggle active state using the component handler bound to mat-slide-toggle
    const component = fixture.componentInstance;
    component.toggleFocusActive(initial[0], false);
    fixture.detectChanges();
    await fixture.whenStable();

    expect(setResearchFocusActive).toHaveBeenCalledWith('crop-stress', false);
    expect(compiled.querySelector('.focus-card.is-inactive')).toBeTruthy();
  });

  it('starts analyze unanalyzed with selected workers, confirms re-analyze all, and renders errors disclosure', async () => {
    const startBatchAnalyze = vi.fn(() =>
      of<BatchAnalyzeStatus>({
        ...idleBatchStatus,
        status: 'running',
        job_id: 'j2',
        total: 1,
        processed: 0,
        max_workers: 5,
      }),
    );
    const failedStatus: BatchAnalyzeStatus = {
      ...idleBatchStatus,
      status: 'completed',
      job_id: 'j1',
      total: 2,
      processed: 2,
      analyzed: 1,
      failed: 1,
      max_workers: 5,
      errors: [{ key: 'K2', citekey: 'jones2023', title: 'Unanalyzed Paper', error: 'timeout' }],
    };

    await TestBed.configureTestingModule({
      imports: [ResearchFocuses],
      providers: [
        {
          provide: ApiClient,
          useValue: makeApiMock([{ id: 'f1', title: 'Crops', description: '', active: true }], {
            batchStatus: failedStatus,
            startBatchAnalyze,
          }),
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(ResearchFocuses);
    fixture.detectChanges();
    await fixture.whenStable();

    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('1 / 2 analyzed');
    expect(compiled.textContent).toContain('(1 unanalyzed)');
    expect(compiled.textContent).toContain('Failed papers (1)');
    expect(compiled.textContent).toContain('@jones2023');

    const analyzeBtn = Array.from(compiled.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Analyze Unanalyzed (1)'),
    );
    expect(analyzeBtn).toBeTruthy();
    expect(analyzeBtn?.disabled).toBe(false);
    analyzeBtn?.click();
    fixture.detectChanges();
    expect(startBatchAnalyze).toHaveBeenCalledWith(false, 5);

    const comp = fixture.componentInstance as unknown as {
      workersControl: { value: number; setValue: (v: number) => void };
      promptReanalyzeAll: () => void;
      confirmAndStartReanalyzeAll: () => void;
      analyzeStore: { status: { set: (s: BatchAnalyzeStatus) => void } };
    };
    expect(comp.workersControl.value).toBe(5);
    comp.workersControl.setValue(8);
    fixture.detectChanges();

    const nextStart = vi.fn(() =>
      of<BatchAnalyzeStatus>({
        ...idleBatchStatus,
        status: 'preparing',
        job_id: 'j3',
        max_workers: 8,
      }),
    );
    comp.analyzeStore.status.set(idleBatchStatus);
    startBatchAnalyze.mockImplementation(nextStart);
    comp.promptReanalyzeAll();
    fixture.detectChanges();

    expect(compiled.textContent).toContain('Re-analyze all 2 papers?');
    expect(compiled.textContent).toContain('with 8 worker(s)');
    comp.confirmAndStartReanalyzeAll();
    fixture.detectChanges();
    expect(nextStart).toHaveBeenCalledWith(true, 8);
  });
});
