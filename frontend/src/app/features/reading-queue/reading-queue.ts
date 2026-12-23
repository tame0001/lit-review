import { DecimalPipe } from '@angular/common';
import { Component, OnInit, computed, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatPaginatorModule, PageEvent } from '@angular/material/paginator';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
import { CollectionItem, PaperSummary } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';

export interface ScoreBucket {
  id: string;
  label: string;
  min: number;
  max: number;
  color: string;
  count: number;
}

const SCORE_BUCKET_SPECS: readonly Omit<ScoreBucket, 'count'>[] = [
  { id: '0-19', label: '0–19', min: -Infinity, max: 20, color: '#94a3b8' },
  { id: '20-39', label: '20–39', min: 20, max: 40, color: '#2563eb' },
  { id: '40-49', label: '40–49', min: 40, max: 50, color: '#f59e0b' },
  { id: '50-59', label: '50–59', min: 50, max: 60, color: '#7c3aed' },
  { id: '60-69', label: '60–69', min: 60, max: 70, color: '#0d9488' },
  { id: '70-79', label: '70–79', min: 70, max: 80, color: '#ea580c' },
  { id: '80+', label: '80+', min: 80, max: Infinity, color: '#16a34a' },
];

@Component({
  selector: 'app-reading-queue',
  imports: [
    DecimalPipe,
    ReactiveFormsModule,
    RouterLink,
    MatButtonModule,
    MatCardModule,
    MatChipsModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatPaginatorModule,
    MatProgressBarModule,
    MatSelectModule,
    MatSnackBarModule,
    MatTableModule,
    MatTooltipModule,
  ],
  templateUrl: './reading-queue.html',
  styleUrl: './reading-queue.scss',
})
export class ReadingQueue implements OnInit {
  private readonly api = inject(ApiClient);
  private readonly snackBar = inject(MatSnackBar);

  private lastSyncVersion = this.api.syncVersion();

  protected readonly filterForm = new FormGroup({
    searchQuery: new FormControl('', { nonNullable: true }),
    statusFilter: new FormControl<'all' | 'unread' | 'read'>('unread', { nonNullable: true }),
    collectionFilter: new FormControl('', { nonNullable: true }),
    tagFilter: new FormControl('', { nonNullable: true }),
    llmFilter: new FormControl<'all' | 'analyzed' | 'unanalyzed'>('all', { nonNullable: true }),
  });

  constructor() {
    this.filterForm.valueChanges.pipe(takeUntilDestroyed()).subscribe((val) => {
      this.searchQuery.set(val.searchQuery ?? '');
      this.statusFilter.set(val.statusFilter ?? 'unread');
      this.collectionFilter.set(val.collectionFilter ?? '');
      this.tagFilter.set(val.tagFilter ?? '');
      this.llmFilter.set(val.llmFilter ?? 'all');
      this.resetPage();
    });

    effect(() => {
      const version = this.api.syncVersion();
      if (version !== this.lastSyncVersion) {
        this.lastSyncVersion = version;
        untracked(() => this.loadData());
      }
    });
  }

  protected readonly displayedColumns = ['score', 'paper', 'status', 'llm', 'citations', 'tags'];

  protected readonly papers = signal<PaperSummary[]>([]);
  protected readonly collections = signal<CollectionItem[]>([]);
  protected readonly loading = signal(true);
  protected readonly error = signal<string | null>(null);
  protected readonly updatingCitekey = signal<string | null>(null);

  // Filters & Pagination
  protected readonly searchQuery = signal('');
  protected readonly statusFilter = signal<'all' | 'unread' | 'read'>('unread');
  protected readonly collectionFilter = signal('');
  protected readonly tagFilter = signal('');
  protected readonly llmFilter = signal<'all' | 'analyzed' | 'unanalyzed'>('all');
  protected readonly selectedBinIds = signal<Set<string>>(new Set());
  protected readonly selectedBinCount = computed(() => this.selectedBinIds().size);
  protected readonly pageIndex = signal(0);
  protected readonly pageSize = signal(25);

  protected readonly unreadPapers = computed(() =>
    this.papers().filter((p) => p.status === 'unread'),
  );

  protected readonly unreadCount = computed(() => this.unreadPapers().length);
  protected readonly readCount = computed(
    () => this.papers().filter((p) => p.status === 'read').length,
  );
  protected readonly analyzedCount = computed(
    () => this.papers().filter((p) => p.llm_analyzed).length,
  );
  protected readonly unanalyzedCount = computed(() =>
    Math.max(0, this.papers().length - this.analyzedCount()),
  );

  protected readonly availableTags = computed(() => {
    const tagSet = new Set<string>();
    for (const p of this.papers()) {
      for (const t of p.tags) {
        tagSet.add(t);
      }
    }
    return Array.from(tagSet).sort((a, b) => a.localeCompare(b));
  });

  protected readonly scopeLabel = computed(() => {
    const status = this.statusFilter();
    if (status === 'unread') return 'Unread';
    if (status === 'read') return 'Read';
    return 'All Papers';
  });

  protected readonly baseFilteredPapers = computed(() => {
    const query = this.searchQuery().trim().toLowerCase();
    const status = this.statusFilter();
    const collection = this.collectionFilter();
    const tag = this.tagFilter();
    const llm = this.llmFilter();

    return this.papers().filter((p) => {
      if (status !== 'all' && p.status !== status) return false;
      if (collection && !p.collections.includes(collection)) return false;
      if (tag && !p.tags.includes(tag)) return false;
      if (llm === 'analyzed' && !p.llm_analyzed) return false;
      if (llm === 'unanalyzed' && p.llm_analyzed) return false;
      if (query) {
        const haystack = [p.title, p.citekey, ...p.authors].join(' ').toLowerCase();
        if (!haystack.includes(query)) return false;
      }
      return true;
    });
  });

  protected readonly scoreBuckets = computed<ScoreBucket[]>(() => {
    const list = this.baseFilteredPapers();
    const counts = SCORE_BUCKET_SPECS.map(() => 0);

    for (const p of list) {
      const score = p.priority_score ?? 0;
      const idx = SCORE_BUCKET_SPECS.findIndex((b) => score >= b.min && score < b.max);
      if (idx !== -1) counts[idx] += 1;
    }

    return SCORE_BUCKET_SPECS.map((spec, idx) => ({ ...spec, count: counts[idx] }));
  });

  protected readonly filteredPapers = computed(() => {
    const selected = this.selectedBinIds();
    const activeBins =
      selected.size > 0 ? SCORE_BUCKET_SPECS.filter((b) => selected.has(b.id)) : null;

    return this.baseFilteredPapers()
      .filter((p) => {
        if (!activeBins) return true;
        const score = p.priority_score ?? 0;
        return activeBins.some((b) => score >= b.min && score < b.max);
      })
      .sort((a, b) => (b.priority_score ?? 0) - (a.priority_score ?? 0));
  });

  protected readonly paginatedPapers = computed(() => {
    const start = this.pageIndex() * this.pageSize();
    return this.filteredPapers().slice(start, start + this.pageSize());
  });

  ngOnInit(): void {
    this.loadData();
  }

  loadData(): void {
    this.loading.set(true);
    this.error.set(null);

    this.api.getCollections().subscribe({
      next: (cols) => this.collections.set(cols),
      error: (err: unknown) => {
        console.warn('Could not load Zotero collections.', err);
      },
    });

    this.api.getPapers({ limit: 2000 }).subscribe({
      next: (items) => {
        this.papers.set(items);
        this.loading.set(false);
      },
      error: (err) => {
        this.error.set(
          err?.error?.detail ||
            'Could not connect to the backend API. Make sure the backend server is running.',
        );
        this.loading.set(false);
      },
    });
  }

  isBinSelected(binId: string): boolean {
    return this.selectedBinIds().has(binId);
  }

  toggleBin(binId: string): void {
    this.selectedBinIds.update((current) => {
      const next = new Set(current);
      if (next.has(binId)) {
        next.delete(binId);
      } else {
        next.add(binId);
      }
      return next;
    });
    this.pageIndex.set(0);
  }

  clearSelectedBins(): void {
    this.selectedBinIds.set(new Set());
    this.pageIndex.set(0);
  }

  onPageChange(event: PageEvent): void {
    this.pageIndex.set(event.pageIndex);
    this.pageSize.set(event.pageSize);
  }

  resetPage(): void {
    this.pageIndex.set(0);
  }

  clearFilters(): void {
    this.filterForm.setValue({
      searchQuery: '',
      statusFilter: 'all',
      collectionFilter: '',
      tagFilter: '',
      llmFilter: 'all',
    });
    this.selectedBinIds.set(new Set());
  }

  adjustBonus(paper: PaperSummary, delta: number): void {
    if (this.updatingCitekey() === paper.citekey) {
      return;
    }
    const nextBonus = Math.round((paper.manual_bonus + delta) * 10) / 10;
    this.updatingCitekey.set(paper.citekey);

    this.api.updateManualBonus(paper.citekey, nextBonus).subscribe({
      next: (res) => {
        this.papers.update((list) =>
          list.map((item) =>
            item.citekey === paper.citekey
              ? { ...item, manual_bonus: res.manual_bonus, priority_score: res.priority_score }
              : item,
          ),
        );
        this.updatingCitekey.set(null);
      },
      error: () => {
        this.updatingCitekey.set(null);
        this.snackBar.open('Could not update manual bonus', 'Close', { duration: 3000 });
      },
    });
  }
}
