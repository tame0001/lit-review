import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { ResearchFocusItem } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';

@Component({
  selector: 'app-research-focuses',
  imports: [
    FormsModule,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressBarModule,
    MatSnackBarModule,
  ],
  templateUrl: './research-focuses.html',
  styleUrl: './research-focuses.scss',
})
export class ResearchFocuses implements OnInit {
  private readonly api = inject(ApiClient);
  private readonly snackBar = inject(MatSnackBar);

  protected readonly focuses = signal<ResearchFocusItem[]>([]);
  protected readonly updatedAt = signal('');
  protected readonly loading = signal(true);
  protected readonly saving = signal(false);
  protected readonly deletingId = signal<string | null>(null);
  protected readonly error = signal<string | null>(null);

  protected readonly newTitle = signal('');
  protected readonly newDescription = signal('');

  ngOnInit(): void {
    this.loadFocuses();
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
    const title = this.newTitle().trim();
    const description = this.newDescription().trim();
    if (title.length < 3 || this.saving()) return;

    this.saving.set(true);
    this.api.addResearchFocus(title, description).subscribe({
      next: (res) => {
        this.focuses.set(res.focuses);
        this.updatedAt.set(res.updated_at);
        this.newTitle.set('');
        this.newDescription.set('');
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
