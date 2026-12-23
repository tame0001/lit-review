import { Component, OnInit, computed, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatMenuModule } from '@angular/material/menu';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { ResearchFocusItem } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { BatchAnalyzeStore } from '../../core/services/batch-analyze';

@Component({
  selector: 'app-research-focuses',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatMenuModule,
    MatProgressBarModule,
    MatSelectModule,
    MatSlideToggleModule,
    MatSnackBarModule,
  ],
  templateUrl: './research-focuses.html',
  styleUrl: './research-focuses.scss',
})
export class ResearchFocuses implements OnInit {
  private readonly api = inject(ApiClient);
  private readonly snackBar = inject(MatSnackBar);
  protected readonly analyzeStore = inject(BatchAnalyzeStore);

  private lastSyncVersion = this.api.syncVersion();

  protected readonly workerOptions = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] as const;
  protected readonly workersControl = new FormControl<number>(5, { nonNullable: true });
  protected readonly maxWorkers = signal(5);

  protected readonly focuses = signal<ResearchFocusItem[]>([]);
  protected readonly updatedAt = signal('');
  protected readonly loading = signal(true);
  protected readonly saving = signal(false);
  protected readonly togglingId = signal<string | null>(null);
  protected readonly deletingId = signal<string | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly canSubmit = signal(false);

  protected readonly totalPapers = signal(0);
  protected readonly analyzedPapers = signal(0);
  protected readonly loadingCounts = signal(true);
  protected readonly confirmReanalyzeAll = signal(false);

  protected readonly unanalyzedPapers = computed(() =>
    Math.max(0, this.totalPapers() - this.analyzedPapers()),
  );
  protected readonly activeFocusCount = computed(
    () => this.focuses().filter((f) => f.active).length,
  );

  protected readonly focusForm = new FormGroup({
    title: new FormControl('', {
      nonNullable: true,
      validators: [Validators.required, Validators.minLength(3)],
    }),
    description: new FormControl('', { nonNullable: true }),
  });

  constructor() {
    this.focusForm.controls.title.valueChanges.pipe(takeUntilDestroyed()).subscribe((title) => {
      this.canSubmit.set(title.trim().length >= 3);
    });

    this.workersControl.valueChanges.pipe(takeUntilDestroyed()).subscribe((val) => {
      const clamped = Math.min(10, Math.max(1, Math.trunc(val)));
      this.maxWorkers.set(clamped);
    });

    effect(() => {
      const busy = this.analyzeStore.isRunning() || this.analyzeStore.starting();
      if (busy) {
        this.workersControl.disable({ emitEvent: false });
      } else {
        this.workersControl.enable({ emitEvent: false });
      }
    });

    effect(() => {
      const version = this.api.syncVersion();
      if (version !== this.lastSyncVersion) {
        this.lastSyncVersion = version;
        untracked(() => this.loadPaperCounts());
      }
    });
  }

  ngOnInit(): void {
    this.loadFocuses();
    this.loadPaperCounts();
    this.analyzeStore.refreshStatus();
  }

  loadPaperCounts(): void {
    this.loadingCounts.set(true);
    this.api.getPapers({ limit: 10000 }).subscribe({
      next: (papers) => {
        this.totalPapers.set(papers.length);
        this.analyzedPapers.set(papers.filter((p) => p.llm_analyzed).length);
        this.loadingCounts.set(false);
      },
      error: () => {
        this.loadingCounts.set(false);
      },
    });
  }

  startAnalyzeUnanalyzed(): void {
    this.confirmReanalyzeAll.set(false);
    this.analyzeStore.start(false, this.maxWorkers());
  }

  promptReanalyzeAll(): void {
    this.confirmReanalyzeAll.set(true);
  }

  cancelReanalyzePrompt(): void {
    this.confirmReanalyzeAll.set(false);
  }

  confirmAndStartReanalyzeAll(): void {
    this.confirmReanalyzeAll.set(false);
    this.analyzeStore.start(true, this.maxWorkers());
  }

  loadFocuses(): void {
    this.loading.set(true);
    this.error.set(null);

    this.api.getResearchFocuses(false).subscribe({
      next: (res) => {
        this.focuses.set(res.focuses);
        this.updatedAt.set(res.updated_at);
        this.loading.set(false);
      },
      error: (err) => {
        this.error.set(err?.error?.detail || 'Could not load research focuses.');
        this.loading.set(false);
      },
    });
  }

  addFocus(): void {
    const { title: rawTitle, description: rawDescription } = this.focusForm.getRawValue();
    const title = rawTitle.trim();
    const description = rawDescription.trim();
    if (title.length < 3 || this.saving()) return;

    this.saving.set(true);
    this.api.addResearchFocus(title, description).subscribe({
      next: (res) => {
        this.focuses.set(res.focuses);
        this.updatedAt.set(res.updated_at);
        this.focusForm.reset({ title: '', description: '' });
        this.saving.set(false);
        this.snackBar.open('Research focus saved', 'Close', { duration: 3000 });
      },
      error: (err) => {
        this.saving.set(false);
        this.snackBar.open(err?.error?.detail || 'Could not save research focus', 'Close', {
          duration: 3500,
        });
      },
    });
  }

  toggleFocusActive(focus: ResearchFocusItem, active: boolean): void {
    if (this.togglingId() === focus.id) return;
    this.togglingId.set(focus.id);

    this.api.setResearchFocusActive(focus.id, active).subscribe({
      next: (res) => {
        this.focuses.set(res.focuses);
        this.updatedAt.set(res.updated_at);
        this.togglingId.set(null);
        this.snackBar.open(
          active ? `Activated "${focus.title}"` : `Paused "${focus.title}"`,
          'Close',
          { duration: 2500 },
        );
      },
      error: (err) => {
        this.togglingId.set(null);
        this.snackBar.open(err?.error?.detail || 'Could not update research focus', 'Close', {
          duration: 3500,
        });
      },
    });
  }

  removeFocus(focusId: string): void {
    if (this.deletingId()) return;
    this.deletingId.set(focusId);

    this.api.deleteResearchFocus(focusId).subscribe({
      next: (res) => {
        this.focuses.set(res.focuses);
        this.updatedAt.set(res.updated_at);
        this.deletingId.set(null);
        this.snackBar.open('Research focus removed', 'Close', { duration: 3000 });
      },
      error: (err) => {
        this.deletingId.set(null);
        this.snackBar.open(err?.error?.detail || 'Could not remove research focus', 'Close', {
          duration: 3500,
        });
      },
    });
  }
}
