import {
  DestroyRef,
  Component,
  OnInit,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { RouterLink } from '@angular/router';
import { ClaimCheckResponse, PaperSummary } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { EvidenceQuote } from '../../shared/evidence-quote/evidence-quote';
import { PaperSelector } from '../../shared/paper-selector/paper-selector';

@Component({
  selector: 'app-claim-checker',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressBarModule,
    RouterLink,
    PaperSelector,
    EvidenceQuote,
  ],
  templateUrl: './claim-checker.html',
  styleUrl: './claim-checker.scss',
})
export class ClaimChecker implements OnInit {
  private readonly api = inject(ApiClient);
  private readonly destroyRef = inject(DestroyRef);

  private readonly copyTimers = new Map<string, ReturnType<typeof setTimeout>>();
  private lastSyncVersion = this.api.syncVersion();

  readonly claimControl = new FormControl('', { nonNullable: true });
  readonly claim = signal('');

  readonly readPapers = signal<PaperSummary[]>([]);
  readonly selectedPapers = signal<PaperSummary[]>([]);
  readonly loadError = signal<string | null>(null);

  readonly isChecking = signal(false);
  readonly checkError = signal<string | null>(null);
  readonly checkResult = signal<ClaimCheckResponse | null>(null);

  readonly copyFeedbackMap = signal<Record<string, string>>({});

  readonly canSubmit = computed(
    () => this.claim().trim().length > 0 && this.selectedPapers().length > 0 && !this.isChecking(),
  );

  constructor() {
    this.claimControl.valueChanges.pipe(takeUntilDestroyed()).subscribe((val) => {
      this.claim.set(val);
    });

    effect(() => {
      const version = this.api.syncVersion();
      if (version !== this.lastSyncVersion) {
        this.lastSyncVersion = version;
        untracked(() => this.loadReadPapers());
      }
    });

    this.destroyRef.onDestroy(() => {
      for (const timer of this.copyTimers.values()) {
        clearTimeout(timer);
      }
      this.copyTimers.clear();
    });
  }

  ngOnInit(): void {
    this.loadReadPapers();
  }

  private loadReadPapers(): void {
    this.api
      .getPapers({ status: 'read', limit: 2000 })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (papers) => {
          this.readPapers.set(papers);
          this.loadError.set(null);
        },
        error: () => {
          this.loadError.set('Could not load read papers from the backend API.');
        },
      });
  }

  runCheck(): void {
    const cleanClaim = this.claim().trim();
    const keys = this.selectedPapers().map((p) => p.key);
    if (!cleanClaim || keys.length === 0 || this.isChecking()) return;

    this.isChecking.set(true);
    this.checkError.set(null);

    this.api
      .checkClaim(cleanClaim, keys)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.checkResult.set(res);
          this.isChecking.set(false);
        },
        error: (err: unknown) => {
          const detail =
            err && typeof err === 'object' && 'error' in err
              ? (err as { error?: { detail?: string } }).error?.detail
              : undefined;
          this.checkError.set(detail ?? 'Claim check failed. Verify backend and Purdue GenAI.');
          this.isChecking.set(false);
        },
      });
  }

  formatRating(rating: number): string {
    return rating > 0 ? `+${rating}` : String(rating);
  }

  ratingTone(rating: number): 'support' | 'neutral' | 'contradict' {
    if (rating > 0) return 'support';
    if (rating < 0) return 'contradict';
    return 'neutral';
  }

  formatAuthors(authors: string[], year: number | null): string {
    const first = authors.length > 0 ? authors[0] : 'Unknown author';
    const suffix = authors.length > 1 ? ' et al.' : '';
    return `${first}${suffix} · ${year ?? 'n.d.'}`;
  }

  async copyCitekey(citekey: string): Promise<void> {
    const token = `@${citekey}`;
    try {
      await navigator.clipboard.writeText(token);
      this.setCopyAnnouncement(citekey, `Copied ${token}`);
    } catch {
      this.setCopyAnnouncement(citekey, `Failed to copy ${token}`);
    }
  }

  private setCopyAnnouncement(citekey: string, message: string): void {
    const existing = this.copyTimers.get(citekey);
    if (existing) clearTimeout(existing);

    this.copyFeedbackMap.update((map) => ({ ...map, [citekey]: message }));
    const timer = setTimeout(() => {
      this.copyFeedbackMap.update((map) => {
        const next = { ...map };
        delete next[citekey];
        return next;
      });
      this.copyTimers.delete(citekey);
    }, 2500);
    this.copyTimers.set(citekey, timer);
  }
}
