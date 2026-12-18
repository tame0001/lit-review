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
import {
  MatAutocompleteModule,
  MatAutocompleteSelectedEvent,
} from '@angular/material/autocomplete';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { RouterLink } from '@angular/router';
import {
  CitationCandidate,
  CitationScreenResponse,
  CitationVerifyResponse,
  PaperSummary,
} from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';

@Component({
  selector: 'app-citation-finder',
  imports: [
    ReactiveFormsModule,
    MatAutocompleteModule,
    MatButtonModule,
    MatCardModule,
    MatCheckboxModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressBarModule,
    RouterLink,
  ],
  templateUrl: './citation-finder.html',
  styleUrl: './citation-finder.scss',
})
export class CitationFinder implements OnInit {
  private readonly api = inject(ApiClient);
  private readonly destroyRef = inject(DestroyRef);

  private readonly lastCopyAnnouncements = new Map<string, string>();
  private readonly copyTimers = new Map<string, ReturnType<typeof setTimeout>>();

  readonly claimControl = new FormControl('', { nonNullable: true });
  readonly maxCandidatesControl = new FormControl(20, { nonNullable: true });
  readonly addPaperControl = new FormControl<PaperSummary | string>('', { nonNullable: true });

  readonly claim = signal('');
  readonly maxCandidates = signal(20);

  readonly libraryPapers = signal<PaperSummary[]>([]);
  readonly addPaperQuery = signal('');

  private lastSyncVersion = this.api.syncVersion();

  readonly isScreening = signal(false);
  readonly screenError = signal<string | null>(null);
  readonly screenResult = signal<CitationScreenResponse | null>(null);
  readonly candidates = signal<CitationCandidate[]>([]);
  readonly selectedKeys = signal<Set<string>>(new Set());

  readonly isVerifying = signal(false);
  readonly verifyError = signal<string | null>(null);
  readonly verifyResult = signal<CitationVerifyResponse | null>(null);

  readonly copyFeedbackMap = signal<Record<string, string>>({});

  readonly selectedCount = computed(() => this.selectedKeys().size);

  readonly filteredLibraryPapers = computed(() => {
    const query = this.addPaperQuery().trim().toLowerCase();
    const existingKeys = new Set(this.candidates().map((candidate) => candidate.key));
    const available = this.libraryPapers().filter((paper) => !existingKeys.has(paper.key));

    if (!query) {
      return available.slice(0, 12);
    }

    return available
      .filter((paper) => {
        const haystack = [
          paper.title,
          paper.citekey,
          paper.authors.join(' '),
          paper.year !== null ? String(paper.year) : '',
        ]
          .join(' ')
          .toLowerCase();
        return haystack.includes(query);
      })
      .slice(0, 15);
  });

  constructor() {
    this.claimControl.valueChanges.pipe(takeUntilDestroyed()).subscribe((val) => {
      this.claim.set(val);
    });

    this.maxCandidatesControl.valueChanges.pipe(takeUntilDestroyed()).subscribe((val) => {
      this.onMaxCandidatesChange(val);
    });

    this.addPaperControl.valueChanges.pipe(takeUntilDestroyed()).subscribe((val) => {
      this.addPaperQuery.set(typeof val === 'string' ? val : '');
    });

    effect(() => {
      const busyScreening = this.isScreening() || this.isVerifying();
      if (busyScreening) {
        this.claimControl.disable({ emitEvent: false });
        this.maxCandidatesControl.disable({ emitEvent: false });
        this.addPaperControl.disable({ emitEvent: false });
      } else {
        this.claimControl.enable({ emitEvent: false });
        this.maxCandidatesControl.enable({ emitEvent: false });
        this.addPaperControl.enable({ emitEvent: false });
      }
    });

    effect(() => {
      const version = this.api.syncVersion();
      if (version !== this.lastSyncVersion) {
        this.lastSyncVersion = version;
        untracked(() => this.loadLibraryPapers());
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
    this.loadLibraryPapers();
  }

  private loadLibraryPapers(): void {
    this.api.getPapers({ limit: 10000 }).subscribe({
      next: (papers) => {
        this.libraryPapers.set(papers);
      },
      error: (err: unknown) => {
        console.warn('Unable to preload library papers for manual citation selection.', err);
      },
    });
  }

  onMaxCandidatesChange(value: number | string): void {
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) {
      return;
    }
    const clamped = Math.min(100, Math.max(1, Math.trunc(parsed)));
    this.maxCandidates.set(clamped);
  }

  screenLibrary(): void {
    const trimmedClaim = this.claim().trim();
    if (!trimmedClaim || this.isScreening() || this.isVerifying()) {
      return;
    }

    this.isScreening.set(true);
    this.screenError.set(null);
    this.verifyError.set(null);
    this.verifyResult.set(null);

    this.api.screenCitations(trimmedClaim, this.maxCandidates()).subscribe({
      next: (res) => {
        this.screenResult.set(res);
        this.candidates.set(res.candidates);
        this.selectedKeys.set(new Set(res.candidates.map((candidate) => candidate.key)));
        this.isScreening.set(false);
      },
      error: (err: unknown) => {
        this.screenError.set(this.extractErrorMessage(err, 'Failed to screen library papers.'));
        this.isScreening.set(false);
      },
    });
  }

  isSelected(key: string): boolean {
    return this.selectedKeys().has(key);
  }

  toggleCandidate(key: string, checked: boolean): void {
    this.selectedKeys.update((current) => {
      const next = new Set(current);
      if (checked) {
        next.add(key);
      } else {
        next.delete(key);
      }
      return next;
    });
  }

  selectAllCandidates(): void {
    this.selectedKeys.set(new Set(this.candidates().map((candidate) => candidate.key)));
  }

  clearSelection(): void {
    this.selectedKeys.set(new Set());
  }

  onAddPaperSelected(event: MatAutocompleteSelectedEvent): void {
    const paper = event.option.value as PaperSummary | undefined;
    if (!paper) {
      return;
    }

    const alreadyPresent = this.candidates().some((candidate) => candidate.key === paper.key);
    if (!alreadyPresent) {
      const manualCandidate: CitationCandidate = {
        key: paper.key,
        citekey: paper.citekey,
        title: paper.title,
        authors: paper.authors,
        year: paper.year,
        priority_score: paper.priority_score,
        has_notes: false,
        score: 0,
        rationale: 'Manually added from library search.',
      };
      this.candidates.update((current) => [manualCandidate, ...current]);
    }

    this.selectedKeys.update((current) => {
      const next = new Set(current);
      next.add(paper.key);
      return next;
    });
    this.addPaperQuery.set('');
    this.addPaperControl.setValue('', { emitEvent: false });
  }

  displayPaperOption(paper: PaperSummary | string | null): string {
    if (!paper || typeof paper === 'string') {
      return typeof paper === 'string' ? paper : '';
    }
    return `${paper.title} (@${paper.citekey})`;
  }

  verifySelected(): void {
    const trimmedClaim = this.claim().trim();
    const keys = this.candidates()
      .map((candidate) => candidate.key)
      .filter((key) => this.selectedKeys().has(key));

    if (
      !trimmedClaim ||
      keys.length === 0 ||
      keys.length > 50 ||
      this.isVerifying() ||
      this.isScreening()
    ) {
      return;
    }

    this.isVerifying.set(true);
    this.verifyError.set(null);

    this.api.verifyCitations(trimmedClaim, keys).subscribe({
      next: (res) => {
        this.verifyResult.set(res);
        this.isVerifying.set(false);
      },
      error: (err: unknown) => {
        this.verifyError.set(
          this.extractErrorMessage(err, 'Failed to verify selected papers against claim.'),
        );
        this.isVerifying.set(false);
      },
    });
  }

  async copyCitekey(citekey: string): Promise<void> {
    const token = `@${citekey}`;
    let baseMessage = `Copied ${token}`;

    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error('Clipboard API unavailable');
      }
      await navigator.clipboard.writeText(token);
    } catch {
      baseMessage = 'Copy failed';
    }

    const previous = this.lastCopyAnnouncements.get(citekey);
    const announcement = previous === baseMessage ? `${baseMessage}\u00A0` : baseMessage;
    this.lastCopyAnnouncements.set(citekey, announcement);

    this.copyFeedbackMap.update((current) => ({
      ...current,
      [citekey]: announcement,
    }));

    const existingTimer = this.copyTimers.get(citekey);
    if (existingTimer) {
      clearTimeout(existingTimer);
    }

    const timer = setTimeout(() => {
      this.copyTimers.delete(citekey);
      this.copyFeedbackMap.update((current) => {
        const next = { ...current };
        delete next[citekey];
        return next;
      });
    }, 2000);
    this.copyTimers.set(citekey, timer);
  }

  formatAuthors(authors: string[], year: number | null): string {
    const authorLabel =
      authors.length === 0
        ? 'Unknown author'
        : authors.length === 1
          ? authors[0]
          : `${authors[0]} et al.`;
    return year !== null ? `${authorLabel} (${year})` : authorLabel;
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
