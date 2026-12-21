import { Component, computed, input } from '@angular/core';

@Component({
  selector: 'app-evidence-quote',
  template: `
    <figure class="evidence-quote">
      <div class="quote-meta">
        <span class="pill source-pill" [class]="'pill source-pill source-' + source()">
          {{ sourceLabel() }}
        </span>
        @if (section()) {
          <span class="pill section-pill">{{ section() }}</span>
        }
        @if (page()) {
          <span class="pill page-pill">{{ page() }}</span>
        }
      </div>
      <blockquote class="quote-text">{{ quote() }}</blockquote>
      @if (relevanceNote()) {
        <figcaption class="quote-note">{{ relevanceNote() }}</figcaption>
      }
    </figure>
  `,
  styles: `
    .evidence-quote {
      margin: 0;
      padding: 0.7rem 0.9rem;
      border-left: 3px solid var(--accent);
      border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
      background: var(--bg-subtle);
      display: grid;
      gap: 0.4rem;
    }

    .quote-meta {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.4rem;
    }

    .pill {
      display: inline-flex;
      align-items: center;
      padding: 0.12rem 0.5rem;
      border-radius: 999px;
      font-size: 0.72rem;
      font-weight: 600;
      letter-spacing: 0.01em;
    }

    .source-full-text {
      background: var(--accent-soft);
      color: var(--accent);
    }

    .source-my-notes {
      background: var(--success-soft);
      color: var(--success);
    }

    .source-abstract {
      background: var(--warning-soft);
      color: var(--warning);
    }

    .section-pill {
      background: var(--bg-surface);
      color: var(--text-secondary);
      border: 1px solid var(--border-color);
    }

    .page-pill {
      background: var(--bg-surface);
      color: var(--text-primary);
      border: 1px solid var(--border-color);
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    }

    .quote-text {
      margin: 0;
      font-size: 0.9rem;
      line-height: 1.5;
      color: var(--text-primary);
    }

    .quote-note {
      font-size: 0.82rem;
      color: var(--text-secondary);
    }
  `,
})
export class EvidenceQuote {
  readonly quote = input.required<string>();
  readonly page = input<string | null>(null);
  readonly section = input('');
  readonly source = input<'full-text' | 'my-notes' | 'abstract'>('full-text');
  readonly relevanceNote = input('');

  readonly sourceLabel = computed(() => {
    switch (this.source()) {
      case 'my-notes':
        return 'My Notes';
      case 'abstract':
        return 'Abstract';
      default:
        return 'Full Text';
    }
  });
}
