import { Component, DestroyRef, computed, effect, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import {
  PaperAskResponse,
  QaPresetItem,
  QuestionAnswer,
  QuestionSpec,
} from '../../../core/models/paper.model';
import { ApiClient } from '../../../core/services/api-client';
import { EvidenceQuote } from '../../../shared/evidence-quote/evidence-quote';
import { QuestionEditor } from '../../../shared/question-editor/question-editor';

export function formatAnswersAsMarkdown(res: PaperAskResponse): string {
  const sourceNote = res.pdf_truncated
    ? `${res.evidence_source}, PDF truncated`
    : res.evidence_source;
  const lines: string[] = [`### Paper Q&A — @${res.citekey} (${sourceNote})`, ''];

  for (const ans of res.answers) {
    lines.push(`- **${ans.question}**`);
    const answerDisplay =
      ans.selected_options.length > 0 && !ans.answer ? ans.selected_options.join(', ') : ans.answer;
    lines.push(`  - Answer (${ans.status.replace('_', ' ')}): ${answerDisplay}`);
    if (ans.quote) {
      const pageSuffix = ans.page ? ` (${ans.page})` : '';
      lines.push(`  > "${ans.quote}"${pageSuffix}`);
    }
  }

  return lines.join('\n');
}

@Component({
  selector: 'app-paper-qa-panel',
  imports: [
    MatButtonModule,
    MatExpansionModule,
    MatIconModule,
    MatProgressBarModule,
    QuestionEditor,
    EvidenceQuote,
  ],
  templateUrl: './paper-qa-panel.html',
  styleUrl: './paper-qa-panel.scss',
})
export class PaperQaPanel {
  private readonly api = inject(ApiClient);
  private readonly destroyRef = inject(DestroyRef);

  private copyTimer: ReturnType<typeof setTimeout> | null = null;
  private lastCitekey = '';

  readonly citekey = input.required<string>();

  readonly expanded = signal(false);
  readonly presetsLoaded = signal(false);
  readonly presets = signal<QaPresetItem[]>([]);
  readonly presetError = signal<string | null>(null);

  readonly questions = signal<QuestionSpec[]>([
    {
      id: null,
      question: '',
      options: [],
      allow_other: true,
      multi_select: false,
      guidance: '',
    },
  ]);

  readonly isAsking = signal(false);
  readonly askError = signal<string | null>(null);
  readonly askResult = signal<PaperAskResponse | null>(null);
  readonly copyStatus = signal('');

  readonly validQuestions = computed(() =>
    this.questions()
      .map((q) => ({ ...q, question: q.question.trim(), guidance: q.guidance.trim() }))
      .filter((q) => q.question.length >= 3),
  );

  readonly canAsk = computed(() => this.validQuestions().length > 0 && !this.isAsking());

  constructor() {
    effect(() => {
      const ck = this.citekey();
      if (this.lastCitekey && this.lastCitekey !== ck) {
        this.askResult.set(null);
        this.askError.set(null);
        this.copyStatus.set('');
      }
      this.lastCitekey = ck;
    });

    this.destroyRef.onDestroy(() => {
      if (this.copyTimer) {
        clearTimeout(this.copyTimer);
        this.copyTimer = null;
      }
    });
  }

  onPanelOpened(): void {
    this.expanded.set(true);
    if (!this.presetsLoaded()) {
      this.loadPresets();
    }
  }

  private loadPresets(): void {
    this.api
      .getQaPresets()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.presets.set(res.presets);
          this.presetsLoaded.set(true);
          this.presetError.set(null);
        },
        error: () => {
          this.presetError.set('Could not load saved question presets.');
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
          this.presetError.set(null);
        },
        error: () => {
          this.presetError.set('Could not save question preset.');
        },
      });
  }

  onDeletePreset(presetId: string): void {
    this.api
      .deleteQaPreset(presetId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.presets.set(res.presets);
          this.presetError.set(null);
        },
        error: () => {
          this.presetError.set('Could not delete question preset.');
        },
      });
  }

  runAsk(): void {
    const ck = this.citekey();
    const valid = this.validQuestions();
    if (!ck || valid.length === 0 || this.isAsking()) return;

    this.isAsking.set(true);
    this.askError.set(null);

    this.api
      .askPaper(ck, valid)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          if (this.citekey() === ck) {
            this.askResult.set(res);
          }
          this.isAsking.set(false);
        },
        error: (err: unknown) => {
          if (this.citekey() === ck) {
            const detail =
              err && typeof err === 'object' && 'error' in err
                ? (err as { error?: { detail?: string } }).error?.detail
                : undefined;
            this.askError.set(detail ?? 'Paper Q&A request failed.');
          }
          this.isAsking.set(false);
        },
      });
  }

  statusLabel(status: QuestionAnswer['status']): string {
    switch (status) {
      case 'found':
        return 'Found';
      case 'partial':
        return 'Partial';
      default:
        return 'Not reported';
    }
  }

  async copyMarkdown(): Promise<void> {
    const result = this.askResult();
    if (!result) return;
    try {
      await navigator.clipboard.writeText(formatAnswersAsMarkdown(result));
      this.setCopyStatus('Copied Markdown');
    } catch {
      this.setCopyStatus('Failed to copy');
    }
  }

  private setCopyStatus(message: string): void {
    if (this.copyTimer) clearTimeout(this.copyTimer);
    this.copyStatus.set(message);
    this.copyTimer = setTimeout(() => {
      this.copyStatus.set('');
      this.copyTimer = null;
    }, 2500);
  }
}
