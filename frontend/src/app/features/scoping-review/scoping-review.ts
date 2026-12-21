import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import {
  QaPresetItem,
  QuestionAnswer,
  QuestionSpec,
  ScopingDecision,
  ScopingExportDecision,
  ScopingGroupFilter,
  ScopingItem,
  ScopingSessionSummary,
} from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { EvidenceQuote } from '../../shared/evidence-quote/evidence-quote';
import { QuestionEditor } from '../../shared/question-editor/question-editor';

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  let binary = '';
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const slice = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...slice);
  }
  return btoa(binary);
}

@Component({
  selector: 'app-scoping-review',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatCardModule,
    MatExpansionModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressBarModule,
    MatSelectModule,
    MatSlideToggleModule,
    QuestionEditor,
    EvidenceQuote,
  ],
  templateUrl: './scoping-review.html',
  styleUrl: './scoping-review.scss',
})
export class ScopingReview implements OnInit {
  private readonly api = inject(ApiClient);
  private readonly destroyRef = inject(DestroyRef);

  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private activeRequestToken = 0;

  // Sessions & presets
  readonly sessions = signal<ScopingSessionSummary[]>([]);
  readonly presets = signal<QaPresetItem[]>([]);
  readonly activeSessionId = signal<string | null>(null);
  readonly activeSession = signal<ScopingSessionSummary | null>(null);
  readonly showNewSessionPanel = signal(false);

  // Import form
  readonly newNameControl = new FormControl('', { nonNullable: true });
  readonly newName = toSignal(this.newNameControl.valueChanges, { initialValue: '' });
  readonly newQueryControl = new FormControl('', { nonNullable: true });
  readonly newLookaheadControl = new FormControl(5, { nonNullable: true });
  readonly newQuestions = signal<QuestionSpec[]>([]);
  readonly selectedFileName = signal('');
  readonly selectedFileBase64 = signal<string | null>(null);
  readonly creatingSession = signal(false);

  // Stage A & settings editing
  readonly screenQueryControl = new FormControl('', { nonNullable: true });
  readonly screenQuery = toSignal(this.screenQueryControl.valueChanges, { initialValue: '' });
  readonly editLookaheadControl = new FormControl(5, { nonNullable: true });
  readonly editQuestions = signal<QuestionSpec[]>([]);
  readonly startingScreen = signal(false);
  readonly savingSettings = signal(false);

  // Stage B queue & active item
  readonly groupFilter = signal<ScopingGroupFilter>('all');
  readonly decisionFilter = signal<ScopingDecision | 'all'>('pending');
  readonly showNoAbstract = signal(false);
  readonly queueItems = signal<ScopingItem[]>([]);
  readonly selectedItemId = signal<number | null>(null);

  // Reviewer edits for current item
  readonly answerDrafts = signal<Record<string, string>>({});
  readonly noteControl = new FormControl('', { nonNullable: true });
  readonly deciding = signal(false);
  readonly rerunning = signal(false);

  // Feedback
  readonly error = signal<string | null>(null);
  readonly statusMessage = signal<string | null>(null);

  readonly activeItem = computed<ScopingItem | null>(() => {
    const items = this.queueItems();
    if (items.length === 0) return null;
    const selectedId = this.selectedItemId();
    if (selectedId !== null) {
      const match = items.find((i) => i.id === selectedId);
      if (match) return match;
    }
    return items[0];
  });

  readonly screeningPercent = computed(() => {
    const sess = this.activeSession();
    if (!sess || sess.screening_total <= 0) return 0;
    return Math.min(100, Math.round((sess.screening_done / sess.screening_total) * 100));
  });

  readonly canCreateSession = computed(
    () =>
      !this.creatingSession() &&
      this.newName().trim().length >= 2 &&
      this.selectedFileBase64() !== null,
  );

  constructor() {
    this.destroyRef.onDestroy(() => this.clearPollTimer());
  }

  ngOnInit(): void {
    this.loadPresets();
    this.loadSessions(true);
  }

  private clearPollTimer(): void {
    if (this.pollTimer !== null) {
      clearTimeout(this.pollTimer);
      this.pollTimer = null;
    }
  }

  private extractDetail(err: unknown, fallback: string): string {
    if (err && typeof err === 'object' && 'error' in err) {
      const detail = (err as { error?: { detail?: string } }).error?.detail;
      if (typeof detail === 'string' && detail.trim()) return detail;
    }
    return fallback;
  }

  loadPresets(): void {
    this.api
      .getQaPresets()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => this.presets.set(res.presets),
        error: () => {
          // Presets are optional convenience; keep page usable if unavailable.
        },
      });
  }

  onSavePreset(event: { name: string; description: string; questions: QuestionSpec[] }): void {
    this.api
      .upsertQaPreset(event.name, event.description, event.questions)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.presets.set(res.presets);
          this.statusMessage.set(`Saved preset "${event.name}".`);
        },
        error: (err) => this.error.set(this.extractDetail(err, 'Could not save question preset.')),
      });
  }

  onDeletePreset(presetId: string): void {
    this.api
      .deleteQaPreset(presetId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.presets.set(res.presets);
          this.statusMessage.set('Deleted question preset.');
        },
        error: (err) =>
          this.error.set(this.extractDetail(err, 'Could not delete question preset.')),
      });
  }

  loadSessions(autoSelect = false): void {
    this.api
      .listScopingSessions()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (list) => {
          this.sessions.set(list);
          if (list.length === 0) {
            this.activeSessionId.set(null);
            this.activeSession.set(null);
            this.queueItems.set([]);
            this.showNewSessionPanel.set(true);
            return;
          }
          if (autoSelect && !this.activeSessionId()) {
            this.selectSession(list[0].id);
          }
        },
        error: (err) => this.error.set(this.extractDetail(err, 'Could not load scoping sessions.')),
      });
  }

  selectSession(sessionId: string): void {
    this.clearPollTimer();
    this.activeSessionId.set(sessionId);
    this.selectedItemId.set(null);
    this.error.set(null);
    this.statusMessage.set(null);

    const found = this.sessions().find((s) => s.id === sessionId);
    if (found) {
      this.syncSessionForms(found);
    }
    this.loadQueue();
  }

  private syncSessionForms(sess: ScopingSessionSummary): void {
    this.activeSession.set(sess);
    this.screenQueryControl.setValue(sess.screening_query);
    this.editLookaheadControl.setValue(sess.lookahead);
    this.editQuestions.set(sess.questions.map((q) => ({ ...q, options: [...q.options] })));
    this.sessions.update((list) => list.map((s) => (s.id === sess.id ? sess : s)));
  }

  async onFileSelected(event: Event): Promise<void> {
    const input = event.target as HTMLInputElement | null;
    const file = input?.files?.[0];
    if (!file) return;

    this.selectedFileName.set(file.name);
    if (!this.newNameControl.value.trim()) {
      const stem = file.name
        .replace(/\.(ris|bib|txt)$/i, '')
        .replace(/[_-]+/g, ' ')
        .trim();
      this.newNameControl.setValue(stem || file.name);
    }
    const buffer = await file.arrayBuffer();
    this.selectedFileBase64.set(arrayBufferToBase64(buffer));
    this.error.set(null);
  }

  createSession(): void {
    const name = this.newNameControl.value.trim();
    const b64 = this.selectedFileBase64();
    if (!name || !b64 || this.creatingSession()) return;

    const validQuestions = this.newQuestions()
      .map((q) => ({ ...q, question: q.question.trim(), guidance: q.guidance.trim() }))
      .filter((q) => q.question.length >= 3);
    const lookahead = Math.max(1, Math.min(10, Number(this.newLookaheadControl.value) || 5));

    this.creatingSession.set(true);
    this.error.set(null);
    this.statusMessage.set(null);

    this.api
      .createScopingSession({
        name,
        filename: this.selectedFileName() || 'upload.ris',
        content_base64: b64,
        screening_query: this.newQueryControl.value.trim(),
        questions: validQuestions,
        lookahead,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (created) => {
          this.creatingSession.set(false);
          this.newNameControl.setValue('');
          this.newQueryControl.setValue('');
          this.newLookaheadControl.setValue(5);
          this.newQuestions.set([]);
          this.selectedFileName.set('');
          this.selectedFileBase64.set(null);
          this.showNewSessionPanel.set(false);
          this.sessions.update((list) => [created, ...list]);
          this.statusMessage.set(
            `Imported ${created.import_stats.eligible_count} eligible paper(s)` +
              ` (${created.import_stats.duplicates_removed} duplicates removed, ` +
              `${created.import_stats.no_abstract_count} quarantined without abstract).`,
          );
          this.selectSession(created.id);
        },
        error: (err) => {
          this.creatingSession.set(false);
          this.error.set(this.extractDetail(err, 'Failed to import bibliography file.'));
        },
      });
  }

  deleteActiveSession(): void {
    const id = this.activeSessionId();
    if (!id) return;
    this.clearPollTimer();

    this.api
      .deleteScopingSession(id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          const remaining = this.sessions().filter((s) => s.id !== id);
          this.sessions.set(remaining);
          this.activeSessionId.set(null);
          this.activeSession.set(null);
          this.queueItems.set([]);
          this.statusMessage.set('Deleted scoping session.');
          if (remaining.length > 0) {
            this.selectSession(remaining[0].id);
          } else {
            this.showNewSessionPanel.set(true);
          }
        },
        error: (err) => this.error.set(this.extractDetail(err, 'Could not delete session.')),
      });
  }

  runCoarseScreen(): void {
    const id = this.activeSessionId();
    const query = this.screenQueryControl.value.trim();
    if (!id || !query || this.startingScreen()) return;

    this.startingScreen.set(true);
    this.error.set(null);

    this.api
      .startScopingScreen(id, query)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.startingScreen.set(false);
          this.statusMessage.set(
            res.screening_status === 'done'
              ? 'Coarse screening already complete.'
              : `Started coarse screening across ${res.screening_total} paper(s).`,
          );
          this.loadQueue();
        },
        error: (err) => {
          this.startingScreen.set(false);
          this.error.set(this.extractDetail(err, 'Could not start coarse screening.'));
        },
      });
  }

  saveSessionSettings(): void {
    const id = this.activeSessionId();
    if (!id || this.savingSettings()) return;

    const validQuestions = this.editQuestions()
      .map((q) => ({ ...q, question: q.question.trim(), guidance: q.guidance.trim() }))
      .filter((q) => q.question.length >= 3);
    const lookahead = Math.max(1, Math.min(10, Number(this.editLookaheadControl.value) || 5));

    this.savingSettings.set(true);
    this.error.set(null);

    this.api
      .updateScopingSession(id, {
        questions: validQuestions,
        lookahead,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updated) => {
          this.savingSettings.set(false);
          this.syncSessionForms(updated);
          this.statusMessage.set(
            'Updated questions and look-ahead. Unreviewed items will refresh automatically.',
          );
          this.loadQueue();
        },
        error: (err) => {
          this.savingSettings.set(false);
          this.error.set(this.extractDetail(err, 'Could not update session settings.'));
        },
      });
  }

  onGroupFilterChange(group: ScopingGroupFilter): void {
    this.groupFilter.set(group);
    this.selectedItemId.set(null);
    this.loadQueue();
  }

  onDecisionFilterChange(decision: ScopingDecision | 'all'): void {
    this.decisionFilter.set(decision);
    this.selectedItemId.set(null);
    this.loadQueue();
  }

  onNoAbstractToggle(checked: boolean): void {
    this.showNoAbstract.set(checked);
    this.selectedItemId.set(null);
    this.loadQueue();
  }

  loadQueue(isPoll = false): void {
    const id = this.activeSessionId();
    if (!id) return;

    this.clearPollTimer();
    const token = ++this.activeRequestToken;

    this.api
      .getScopingQueue(id, {
        group: this.groupFilter(),
        decision: this.decisionFilter(),
        include_no_abstract: this.showNoAbstract(),
        limit: 12,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          if (token !== this.activeRequestToken || this.activeSessionId() !== id) return;
          const prevSession = this.activeSession();
          if (isPoll && prevSession) {
            this.activeSession.set(res.session);
            this.sessions.update((list) =>
              list.map((s) => (s.id === res.session.id ? res.session : s)),
            );
          } else {
            this.syncSessionForms(res.session);
          }
          this.queueItems.set(res.items);

          const current = this.activeItem();
          if (current) {
            this.selectedItemId.set(current.id);
            if (!isPoll) {
              this.initDraftsForItem(current);
            }
          } else {
            this.selectedItemId.set(null);
          }

          const hasPendingQa =
            !this.showNoAbstract() &&
            res.session.questions.length > 0 &&
            res.items.some((i) => i.qa_status === 'pending' || i.qa_status === 'running');
          if (res.session.screening_status === 'running' || hasPendingQa) {
            this.pollTimer = setTimeout(() => this.loadQueue(true), 2000);
          }
        },
        error: (err) => {
          if (token !== this.activeRequestToken) return;
          this.error.set(this.extractDetail(err, 'Could not load review queue.'));
        },
      });
  }

  selectQueueItem(item: ScopingItem): void {
    this.selectedItemId.set(item.id);
    this.initDraftsForItem(item);
  }

  private initDraftsForItem(item: ScopingItem): void {
    const drafts: Record<string, string> = {};
    for (const ans of item.qa_answers) {
      drafts[ans.question_id] = item.user_answers[ans.question_id] ?? ans.answer;
    }
    for (const [k, v] of Object.entries(item.user_answers)) {
      if (!(k in drafts)) drafts[k] = v;
    }
    this.answerDrafts.set(drafts);
    this.noteControl.setValue(item.user_note);
  }

  onAnswerDraftInput(questionId: string, event: Event): void {
    const target = event.target as HTMLInputElement | null;
    this.answerDrafts.update((drafts) => ({
      ...drafts,
      [questionId]: target?.value ?? '',
    }));
  }

  decideActiveItem(decision: ScopingDecision): void {
    const sid = this.activeSessionId();
    const item = this.activeItem();
    if (!sid || !item || this.deciding()) return;

    this.deciding.set(true);
    this.error.set(null);

    this.api
      .decideScopingItem(sid, item.id, {
        decision,
        user_answers: this.answerDrafts(),
        user_note: this.noteControl.value,
        group: this.groupFilter(),
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.deciding.set(false);
          this.activeSession.update((sess) => (sess ? { ...sess, counts: res.counts } : sess));
          this.selectedItemId.set(res.next_item?.id ?? null);
          if (res.next_item) {
            this.initDraftsForItem(res.next_item);
          }
          this.loadQueue();
        },
        error: (err) => {
          this.deciding.set(false);
          this.error.set(this.extractDetail(err, 'Could not save decision.'));
        },
      });
  }

  rerunActiveItem(): void {
    const sid = this.activeSessionId();
    const item = this.activeItem();
    if (!sid || !item || item.is_no_abstract || this.rerunning()) return;

    this.rerunning.set(true);
    this.error.set(null);

    this.api
      .rerunScopingItem(sid, item.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.rerunning.set(false);
          this.loadQueue();
        },
        error: (err) => {
          this.rerunning.set(false);
          this.error.set(this.extractDetail(err, 'Could not re-run Q&A for this item.'));
        },
      });
  }

  csvExportUrl(): string {
    const sid = this.activeSessionId();
    return sid ? this.api.scopingCsvExportUrl(sid) : '#';
  }

  risExportUrl(decision: ScopingExportDecision): string {
    const sid = this.activeSessionId();
    return sid ? this.api.scopingRisExportUrl(sid, decision) : '#';
  }

  qaStatusLabel(status: QuestionAnswer['status']): string {
    switch (status) {
      case 'found':
        return 'Found';
      case 'partial':
        return 'Partial';
      default:
        return 'Not reported';
    }
  }
}
