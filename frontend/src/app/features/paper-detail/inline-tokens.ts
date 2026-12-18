import { Component, input } from '@angular/core';

export interface InlineToken {
  kind: 'text' | 'bold' | 'italic' | 'code' | 'wikilink' | 'link';
  text: string;
  url?: string;
}

@Component({
  selector: 'app-inline-tokens',
  template: `
    @for (tok of tokens(); track $index) {
      @switch (tok.kind) {
        @case ('bold') {
          <strong>{{ tok.text }}</strong>
        }
        @case ('italic') {
          <em>{{ tok.text }}</em>
        }
        @case ('code') {
          <code class="inline-code">{{ tok.text }}</code>
        }
        @case ('wikilink') {
          <span class="wikilink">{{ tok.text }}</span>
        }
        @case ('link') {
          <a class="deep-link" [href]="tok.url" target="_blank" rel="noopener">{{ tok.text }}</a>
        }
        @default {
          <span>{{ tok.text }}</span>
        }
      }
    }
  `,
  styles: `
    .inline-code {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 0.85em;
      padding: 0.08rem 0.35rem;
      border-radius: 4px;
      background: var(--mat-sys-surface-container-high);
    }

    .wikilink {
      display: inline-block;
      padding: 0.05rem 0.45rem;
      border-radius: 999px;
      background: var(--mat-sys-secondary-container);
      color: var(--mat-sys-on-secondary-container);
      font-size: 0.86em;
      font-weight: 500;
    }
  `,
})
export class InlineTokens {
  readonly tokens = input.required<InlineToken[]>();
}
