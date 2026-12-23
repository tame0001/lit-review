import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { BatchAnalyzeStatus } from '../models/paper.model';
import { ApiClient } from './api-client';

const IDLE_STATUS: BatchAnalyzeStatus = {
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

const ACTIVE_STATES = new Set(['preparing', 'running', 'cancelling']);
const POLL_INTERVAL_MS = 2500;
const REFRESH_EVERY_N_ANALYZED = 5;

@Injectable({ providedIn: 'root' })
export class BatchAnalyzeStore {
  private readonly api = inject(ApiClient);
  private readonly destroyRef = inject(DestroyRef);

  private pollTimer: ReturnType<typeof setInterval> | null = null;
  private lastJobId: string | null = null;
  private lastRefreshedAnalyzed = 0;

  private readonly dismissedJobId = signal<string | null>(null);

  readonly status = signal<BatchAnalyzeStatus>(IDLE_STATUS);
  readonly starting = signal(false);
  readonly cancellingRequest = signal(false);
  readonly errorMessage = signal<string | null>(null);

  readonly isRunning = computed(() => ACTIVE_STATES.has(this.status().status));

  readonly showPanel = computed(() => {
    const s = this.status();
    return s.status !== 'idle' && this.dismissedJobId() !== s.job_id;
  });

  readonly progressPercent = computed(() => {
    const s = this.status();
    return s.total > 0 ? Math.min(100, Math.round((s.processed / s.total) * 100)) : 0;
  });

  constructor() {
    this.destroyRef.onDestroy(() => this.stopPolling());
  }

  refreshStatus(): void {
    this.api.getBatchAnalyzeStatus().subscribe({
      next: (next) => this.applyStatus(next),
      error: () => {
        // Silently ignore transient offline checks on initial app load.
      },
    });
  }

  start(force = false, maxWorkers = 5): void {
    if (this.starting() || this.isRunning()) {
      return;
    }

    this.starting.set(true);
    this.errorMessage.set(null);
    this.dismissedJobId.set(null);

    this.api.startBatchAnalyze(force, maxWorkers).subscribe({
      next: (next) => {
        this.starting.set(false);
        this.applyStatus(next);
      },
      error: (err: unknown) => {
        this.starting.set(false);
        this.errorMessage.set(this.extractErrorMessage(err, 'Could not start batch LLM analysis.'));
        this.refreshStatus();
      },
    });
  }

  cancel(): void {
    if (this.cancellingRequest() || !this.isRunning()) {
      return;
    }

    this.cancellingRequest.set(true);
    this.api.cancelBatchAnalyze().subscribe({
      next: (next) => {
        this.cancellingRequest.set(false);
        this.applyStatus(next);
      },
      error: (err: unknown) => {
        this.cancellingRequest.set(false);
        this.errorMessage.set(
          this.extractErrorMessage(err, 'Could not cancel batch LLM analysis.'),
        );
      },
    });
  }

  dismiss(): void {
    this.dismissedJobId.set(this.status().job_id);
    this.errorMessage.set(null);
  }

  private applyStatus(next: BatchAnalyzeStatus): void {
    const wasRunning = this.isRunning();
    const nowRunning = ACTIVE_STATES.has(next.status);

    if (next.job_id !== this.lastJobId) {
      this.lastJobId = next.job_id;
      this.lastRefreshedAnalyzed = 0;
    }

    this.status.set(next);

    if (nowRunning) {
      this.ensurePolling();
      if (next.analyzed - this.lastRefreshedAnalyzed >= REFRESH_EVERY_N_ANALYZED) {
        this.lastRefreshedAnalyzed = next.analyzed;
        this.api.notifyDataChanged();
      }
      return;
    }

    this.stopPolling();
    if (wasRunning) {
      this.lastRefreshedAnalyzed = next.analyzed;
      this.api.notifyDataChanged();
    }
  }

  private ensurePolling(): void {
    if (this.pollTimer !== null) {
      return;
    }
    this.pollTimer = setInterval(() => {
      this.refreshStatus();
    }, POLL_INTERVAL_MS);
  }

  private stopPolling(): void {
    if (this.pollTimer !== null) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  }

  private extractErrorMessage(err: unknown, fallback: string): string {
    if (typeof err === 'object' && err !== null) {
      const maybeHttp = err as { error?: { detail?: string }; message?: string };
      if (typeof maybeHttp.error?.detail === 'string' && maybeHttp.error.detail.trim()) {
        return maybeHttp.error.detail;
      }
      if (typeof maybeHttp.message === 'string' && maybeHttp.message.trim()) {
        return maybeHttp.message;
      }
    }
    return fallback;
  }
}
