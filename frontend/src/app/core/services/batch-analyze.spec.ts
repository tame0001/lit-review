import { TestBed } from '@angular/core/testing';
import { of, throwError } from 'rxjs';
import { afterEach, beforeEach, vi } from 'vitest';
import { BatchAnalyzeStatus } from '../models/paper.model';
import { ApiClient } from './api-client';
import { BatchAnalyzeStore } from './batch-analyze';

const makeStatus = (overrides: Partial<BatchAnalyzeStatus> = {}): BatchAnalyzeStatus => ({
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
  ...overrides,
});

describe('BatchAnalyzeStore', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('starts, polls until completion, notifies data changes, cancels, and dismisses', () => {
    const startBatchAnalyze = vi.fn(() =>
      of(makeStatus({ status: 'preparing', job_id: 'job1', total: 0 })),
    );
    const getBatchAnalyzeStatus = vi
      .fn()
      .mockReturnValueOnce(
        of(
          makeStatus({
            status: 'running',
            job_id: 'job1',
            total: 10,
            processed: 5,
            analyzed: 5,
            active_papers: ['smith2024'],
          }),
        ),
      )
      .mockReturnValueOnce(
        of(
          makeStatus({
            status: 'completed',
            job_id: 'job1',
            total: 10,
            processed: 10,
            analyzed: 10,
          }),
        ),
      );
    const cancelBatchAnalyze = vi.fn(() =>
      of(makeStatus({ status: 'cancelling', job_id: 'job1', total: 10, processed: 5 })),
    );
    const notifyDataChanged = vi.fn();

    TestBed.configureTestingModule({
      providers: [
        BatchAnalyzeStore,
        {
          provide: ApiClient,
          useValue: {
            startBatchAnalyze,
            getBatchAnalyzeStatus,
            cancelBatchAnalyze,
            notifyDataChanged,
          },
        },
      ],
    });

    const store = TestBed.inject(BatchAnalyzeStore);
    expect(store.isRunning()).toBe(false);

    store.start(false, 5);
    expect(startBatchAnalyze).toHaveBeenCalledWith(false, 5);
    expect(store.isRunning()).toBe(true);
    expect(store.showPanel()).toBe(true);

    vi.advanceTimersByTime(2500);
    expect(store.status().status).toBe('running');
    expect(store.progressPercent()).toBe(50);
    expect(notifyDataChanged).toHaveBeenCalledTimes(1);

    store.cancel();
    expect(cancelBatchAnalyze).toHaveBeenCalledTimes(1);

    vi.advanceTimersByTime(2500);
    expect(store.status().status).toBe('completed');
    expect(store.isRunning()).toBe(false);
    expect(notifyDataChanged).toHaveBeenCalledTimes(2);

    store.dismiss();
    expect(store.showPanel()).toBe(false);
  });

  it('surfaces backend error detail when start fails', () => {
    const startBatchAnalyze = vi.fn(() =>
      throwError(() => ({ error: { detail: 'Missing GENAI_API_KEY' } })),
    );
    const getBatchAnalyzeStatus = vi.fn(() => of(makeStatus()));

    TestBed.configureTestingModule({
      providers: [
        BatchAnalyzeStore,
        {
          provide: ApiClient,
          useValue: {
            startBatchAnalyze,
            getBatchAnalyzeStatus,
            cancelBatchAnalyze: vi.fn(),
            notifyDataChanged: vi.fn(),
          },
        },
      ],
    });

    const store = TestBed.inject(BatchAnalyzeStore);
    store.start(false);
    expect(store.errorMessage()).toBe('Missing GENAI_API_KEY');
    expect(store.isRunning()).toBe(false);
  });
});
