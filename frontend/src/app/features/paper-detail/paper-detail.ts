import { DecimalPipe } from '@angular/common';
import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { combineLatest } from 'rxjs';
import { PaperDetailResponse } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { InlineToken, InlineTokens } from './inline-tokens';
import { PaperQaPanel } from './paper-qa-panel/paper-qa-panel';

export type { InlineToken };

export interface ParsedLine {
  kind: 'subheading' | 'bullet' | 'sub-bullet' | 'blockquote' | 'paragraph';
  level?: number;
  label?: string;
  tokens: InlineToken[];
  linkLabel?: string;
  linkUrl?: string;
}

export interface ParsedSection {
  heading: string;
  lines: ParsedLine[];
  rawLines: string[];
}

@Component({
  selector: 'app-paper-detail',
  imports: [
    DecimalPipe,
    RouterLink,
    MatButtonModule,
    MatCardModule,
    MatChipsModule,
    MatIconModule,
    MatProgressBarModule,
    MatSnackBarModule,
    InlineTokens,
    PaperQaPanel,
  ],
  templateUrl: './paper-detail.html',
  styleUrl: './paper-detail.scss',
})
export class PaperDetail implements OnInit {
  private readonly route = inject(ActivatedRoute);
  private readonly api = inject(ApiClient);
  private readonly snackBar = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly citekey = signal('');
  protected readonly itemKey = signal<string | null>(null);
  protected readonly detail = signal<PaperDetailResponse | null>(null);
  protected readonly loading = signal(true);
  protected readonly notFound = signal(false);
  protected readonly error = signal<string | null>(null);

  protected readonly updatingBonus = signal(false);
  protected readonly updatingStatus = signal(false);
  protected readonly syncingPaper = signal(false);
  protected readonly analyzingPaper = signal(false);

  protected readonly meta = computed<Record<string, unknown>>(() => this.detail()?.metadata ?? {});

  protected readonly title = computed(() => String(this.meta()['title'] ?? this.citekey()));
  protected readonly authors = computed<string[]>(() => {
    const val = this.meta()['authors'];
    return Array.isArray(val) ? val.map(String) : [];
  });
  protected readonly year = computed(() => this.meta()['year'] as number | null);
  protected readonly doi = computed(() => (this.meta()['doi'] as string | null) ?? null);
  protected readonly status = computed(() => String(this.meta()['status'] ?? 'unread'));
  protected readonly priorityScore = computed(() => Number(this.meta()['priority_score'] ?? 0));
  protected readonly manualBonus = computed(() => Number(this.meta()['manual_bonus'] ?? 0));
  protected readonly llmAnalyzed = computed(() => Boolean(this.meta()['llm_analyzed']));
  protected readonly llmSource = computed(() => String(this.meta()['llm_source'] ?? 'neither'));
  protected readonly llmAnalyzedAt = computed(
    () => (this.meta()['llm_analyzed_at'] as string | null) ?? null,
  );
  protected readonly tags = computed<string[]>(() => {
    const val = this.meta()['tags'];
    return Array.isArray(val) ? val.map(String) : [];
  });
  protected readonly scite = computed(() => ({
    supporting: Number(this.meta()['scite_supporting'] ?? 0),
    contrasting: Number(this.meta()['scite_contrasting'] ?? 0),
    mentioning: Number(this.meta()['scite_mentioning'] ?? 0),
    total: Number(this.meta()['scite_total_citations'] ?? 0),
  }));

  protected readonly parsedBody = computed(() => {
    const content = this.detail()?.content ?? '';
    return this.parseObsidianMarkdown(content);
  });

  ngOnInit(): void {
    combineLatest([this.route.paramMap, this.route.queryParamMap])
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(([params, queryParams]) => {
        const ck = params.get('citekey') ?? '';
        const qKey = queryParams.get('key');
        this.citekey.set(ck);
        this.itemKey.set(qKey);
        this.detail.set(null);
        this.loadDetail(ck);
      });
  }

  private resolveItemKey(citekey: string): void {
    this.api.getPapers({ limit: 10000 }).subscribe({
      next: (papers) => {
        if (this.citekey() !== citekey) return;
        const match = papers.find((p) => p.citekey === citekey);
        if (match) {
          this.itemKey.set(match.key);
        }
      },
      error: (err: unknown) => {
        console.warn(`Could not resolve Zotero item key for @${citekey}.`, err);
      },
    });
  }

  loadDetail(citekey: string = this.citekey()): void {
    this.loading.set(true);
    this.notFound.set(false);
    this.error.set(null);

    this.api.getPaperDetail(citekey).subscribe({
      next: (res) => {
        if (this.citekey() !== citekey) return;
        this.detail.set(res);
        if (res.zotero_key) {
          this.itemKey.set(res.zotero_key);
        } else if (!this.itemKey()) {
          this.resolveItemKey(citekey);
        }
        this.loading.set(false);
      },
      error: (err) => {
        if (this.citekey() !== citekey) return;
        this.loading.set(false);
        if (err?.status === 404) {
          this.notFound.set(true);
          if (!this.itemKey()) {
            this.resolveItemKey(citekey);
          }
        } else {
          this.error.set(err?.error?.detail || 'Failed to load paper details.');
        }
      },
    });
  }

  adjustBonus(delta: number): void {
    if (this.updatingBonus() || !this.detail()) return;
    const nextBonus = Math.round((this.manualBonus() + delta) * 10) / 10;
    this.updatingBonus.set(true);

    this.api.updateManualBonus(this.citekey(), nextBonus).subscribe({
      next: (res) => {
        this.detail.update((d) =>
          d
            ? {
                ...d,
                metadata: {
                  ...d.metadata,
                  manual_bonus: res.manual_bonus,
                  priority_score: res.priority_score,
                },
              }
            : d,
        );
        this.updatingBonus.set(false);
      },
      error: () => {
        this.updatingBonus.set(false);
        this.snackBar.open('Could not update manual bonus', 'Close', { duration: 3000 });
      },
    });
  }

  toggleReadStatus(): void {
    if (this.updatingStatus() || !this.detail()) return;
    const nextStatus: 'read' | 'unread' = this.status() === 'read' ? 'unread' : 'read';
    this.updatingStatus.set(true);

    this.api.updatePaperStatus(this.citekey(), nextStatus).subscribe({
      next: (res) => {
        this.detail.update((d) =>
          d ? { ...d, metadata: { ...d.metadata, status: res.status } } : d,
        );
        this.updatingStatus.set(false);
        this.snackBar.open(`Marked as ${res.status}`, 'Close', { duration: 3000 });
      },
      error: () => {
        this.updatingStatus.set(false);
        this.snackBar.open('Could not update paper status', 'Close', { duration: 3000 });
      },
    });
  }

  syncSinglePaper(force = true): void {
    const key = this.itemKey();
    if (!key || this.syncingPaper()) return;

    this.syncingPaper.set(true);
    this.api.syncPaper(key, force).subscribe({
      next: (res) => {
        this.syncingPaper.set(false);
        this.snackBar.open(`Synced (${res.status}, ${res.highlights} highlight(s))`, 'Close', {
          duration: 3500,
        });
        this.loadDetail();
      },
      error: (err) => {
        this.syncingPaper.set(false);
        this.snackBar.open(err?.error?.detail || 'Paper sync failed', 'Close', {
          duration: 4000,
        });
      },
    });
  }

  runLlmAnalysis(force = false): void {
    const key = this.itemKey();
    if (!key || this.analyzingPaper()) return;

    this.analyzingPaper.set(true);
    this.api.analyzePaper(key, force).subscribe({
      next: (res) => {
        this.analyzingPaper.set(false);
        this.snackBar.open(
          res.status === 'skipped_already_analyzed'
            ? 'Already analyzed — click "Force Re-analyze" to rerun'
            : `LLM analysis complete (score: ${res.priority_score})`,
          'Close',
          { duration: 4000 },
        );
        this.loadDetail();
      },
      error: (err) => {
        this.analyzingPaper.set(false);
        this.snackBar.open(err?.error?.detail || 'LLM analysis failed', 'Close', {
          duration: 4500,
        });
      },
    });
  }

  private parseObsidianMarkdown(content: string): {
    abstract: string;
    sections: ParsedSection[];
  } {
    const withoutComments = content.replace(/<!--[\s\S]*?-->/g, '');
    const lines = withoutComments.split(/\r?\n/);
    const abstractLines: string[] = [];
    const sections: ParsedSection[] = [];
    let current: ParsedSection | null = null;
    let inAbstract = false;
    let inPersonalNotes = false;
    let paragraphBuffer: string[] = [];

    const flushParagraph = (): void => {
      if (!current || paragraphBuffer.length === 0) {
        paragraphBuffer = [];
        return;
      }
      const joined = paragraphBuffer.join(' ');
      current.rawLines.push(joined);
      current.lines.push({
        kind: 'paragraph',
        tokens: this.parseInlineTokens(joined),
      });
      paragraphBuffer = [];
    };

    for (const line of lines) {
      if (line.startsWith('> [!ABSTRACT]')) {
        flushParagraph();
        inAbstract = true;
        continue;
      }
      if (inAbstract) {
        if (line.startsWith('>')) {
          abstractLines.push(line.replace(/^>\s?/, ''));
          continue;
        }
        inAbstract = false;
      }

      const trimmed = line.trim();

      if (!inPersonalNotes && line.startsWith('## ')) {
        flushParagraph();
        const heading = line.replace(/^##\s+/, '').trim();
        current = {
          heading,
          lines: [],
          rawLines: [],
        };
        sections.push(current);
        if (heading.includes('My Personal Reading Notes')) {
          inPersonalNotes = true;
        }
        continue;
      }

      if (!current) {
        continue;
      }

      if (!trimmed) {
        flushParagraph();
        continue;
      }

      const headingMatch = inPersonalNotes ? trimmed.match(/^(#{2,6})\s+(.+)$/) : null;
      if (headingMatch) {
        flushParagraph();
        current.rawLines.push(trimmed);
        current.lines.push({
          kind: 'subheading',
          level: headingMatch[1].length,
          tokens: this.parseInlineTokens(headingMatch[2].trim()),
        });
        continue;
      }

      if (trimmed.startsWith('>') || /^\s*[-*]\s+/.test(line)) {
        flushParagraph();
        current.rawLines.push(trimmed);
        current.lines.push(this.parseMarkdownLine(line));
        continue;
      }

      paragraphBuffer.push(trimmed);
    }

    flushParagraph();

    return {
      abstract: abstractLines.join('\n').trim(),
      sections,
    };
  }

  private parseMarkdownLine(rawLine: string): ParsedLine {
    const trimmed = rawLine.trim();
    let kind: ParsedLine['kind'] = 'paragraph';
    let body = trimmed;

    if (trimmed.startsWith('>')) {
      kind = 'blockquote';
      body = trimmed.replace(/^>\s?/, '');
    } else if (/^\s{2,}[-*]\s+/.test(rawLine)) {
      kind = 'sub-bullet';
      body = trimmed.replace(/^[-*]\s+/, '');
    } else if (/^[-*]\s+/.test(trimmed)) {
      kind = 'bullet';
      body = trimmed.replace(/^[-*]\s+/, '');
    }

    let label: string | undefined;
    const labelMatch =
      body.match(/^\*\*([^*:]+):\*\*\s*(.*)$/) ?? body.match(/^\*\*([^*]+)\*\*:\s*(.*)$/);
    if (labelMatch) {
      label = labelMatch[1].trim();
      body = labelMatch[2].trim();
    }

    let linkLabel: string | undefined;
    let linkUrl: string | undefined;
    const linkMatch = body.match(/^(.*?)\s*\(\[([^\]]+)\]\(([^)]+)\)\)\s*$/);
    if (linkMatch) {
      const candidateUrl = linkMatch[3].trim();
      if (this.isSafeUrl(candidateUrl)) {
        body = linkMatch[1].trim();
        linkLabel = linkMatch[2].trim();
        linkUrl = candidateUrl;
      }
    }

    return {
      kind,
      label,
      tokens: this.parseInlineTokens(body),
      linkLabel,
      linkUrl,
    };
  }

  private isSafeUrl(url: string): boolean {
    return /^(https?:|zotero:)\/\//i.test(url.trim());
  }

  private parseInlineTokens(input: string): InlineToken[] {
    const tokens: InlineToken[] = [];
    const pattern =
      /\*\*([^*]+)\*\*|`([^`]+)`|\[\[([^\]]+)\]\]|\[([^\]]+)\]\(([^)]+)\)|\*([^*]+)\*/g;
    let lastIndex = 0;

    for (const match of input.matchAll(pattern)) {
      const idx = match.index ?? 0;
      if (idx > lastIndex) {
        tokens.push({ kind: 'text', text: input.slice(lastIndex, idx) });
      }

      if (match[1] !== undefined) {
        tokens.push({ kind: 'bold', text: match[1] });
      } else if (match[2] !== undefined) {
        tokens.push({ kind: 'code', text: match[2] });
      } else if (match[3] !== undefined) {
        const parts = match[3].split('|');
        const display = (parts[1] ?? parts[0]).trim();
        tokens.push({ kind: 'wikilink', text: display });
      } else if (match[4] !== undefined && match[5] !== undefined) {
        const url = match[5].trim();
        if (this.isSafeUrl(url)) {
          tokens.push({ kind: 'link', text: match[4], url });
        } else {
          tokens.push({ kind: 'text', text: match[4] });
        }
      } else if (match[6] !== undefined) {
        tokens.push({ kind: 'italic', text: match[6] });
      }

      lastIndex = idx + match[0].length;
    }

    if (lastIndex < input.length) {
      tokens.push({ kind: 'text', text: input.slice(lastIndex) });
    }

    return tokens.length > 0 ? tokens : [{ kind: 'text', text: input }];
  }
}
