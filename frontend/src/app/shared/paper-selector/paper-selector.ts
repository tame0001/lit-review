import { Component, computed, input, model, signal } from '@angular/core';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import {
  MatAutocompleteModule,
  MatAutocompleteSelectedEvent,
} from '@angular/material/autocomplete';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { PaperSummary } from '../../core/models/paper.model';

@Component({
  selector: 'app-paper-selector',
  imports: [
    ReactiveFormsModule,
    MatAutocompleteModule,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
  ],
  templateUrl: './paper-selector.html',
  styleUrl: './paper-selector.scss',
})
export class PaperSelector {
  readonly papers = input.required<PaperSummary[]>();
  readonly maxSelected = input(10);
  readonly recommendedHint = input('1–5 papers recommended (mostly 1–3)');
  readonly disabled = input(false);
  readonly label = input('Add Read Paper');
  readonly placeholder = input('Search by title, @citekey, author, or year');

  readonly selectedPapers = model<PaperSummary[]>([]);

  readonly searchControl = new FormControl<PaperSummary | string>('', { nonNullable: true });
  private readonly query = signal('');

  readonly isAtLimit = computed(() => this.selectedPapers().length >= this.maxSelected());

  readonly filteredPapers = computed(() => {
    const selectedKeys = new Set(this.selectedPapers().map((p) => p.key));
    const available = this.papers().filter((p) => !selectedKeys.has(p.key));
    const q = this.query().trim().toLowerCase();

    if (!q) {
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
        return haystack.includes(q);
      })
      .slice(0, 15);
  });

  onSearchInput(event: Event): void {
    const target = event.target as HTMLInputElement | null;
    this.query.set(target?.value ?? '');
  }

  displayPaperOption = (value: PaperSummary | string | null): string => {
    if (!value || typeof value === 'string') return '';
    return value.title;
  };

  onOptionSelected(event: MatAutocompleteSelectedEvent): void {
    const paper = event.option.value as PaperSummary;
    this.searchControl.setValue('');
    this.query.set('');
    if (!paper || this.isAtLimit() || this.disabled()) return;
    if (this.selectedPapers().some((p) => p.key === paper.key)) return;
    this.selectedPapers.update((list) => [...list, paper]);
  }

  removePaper(key: string): void {
    this.selectedPapers.update((list) => list.filter((p) => p.key !== key));
  }

  clearAll(): void {
    this.selectedPapers.set([]);
  }

  formatAuthors(authors: string[], year: number | null): string {
    const first = authors.length > 0 ? authors[0] : 'Unknown author';
    const suffix = authors.length > 1 ? ' et al.' : '';
    return `${first}${suffix} · ${year ?? 'n.d.'}`;
  }
}
