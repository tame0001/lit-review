import { Component, computed, input, model, output, signal } from '@angular/core';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { QaPresetItem, QuestionSpec } from '../../core/models/paper.model';

@Component({
  selector: 'app-question-editor',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatSelectModule,
    MatSlideToggleModule,
  ],
  templateUrl: './question-editor.html',
  styleUrl: './question-editor.scss',
})
export class QuestionEditor {
  readonly questions = model<QuestionSpec[]>([]);
  readonly presets = input<QaPresetItem[]>([]);
  readonly maxQuestions = input(15);
  readonly disabled = input(false);
  readonly showPresets = input(true);

  readonly savePreset = output<{ name: string; description: string; questions: QuestionSpec[] }>();
  readonly deletePreset = output<string>();

  readonly selectedPresetId = signal('');
  readonly showSaveRow = signal(false);
  readonly presetNameControl = new FormControl('', { nonNullable: true });
  readonly presetDescControl = new FormControl('', { nonNullable: true });

  readonly optionDrafts = signal<Record<number, string>>({});

  readonly canAddQuestion = computed(
    () => !this.disabled() && this.questions().length < this.maxQuestions(),
  );

  readonly hasValidQuestions = computed(() =>
    this.questions().some((q) => q.question.trim().length >= 3),
  );

  addQuestion(): void {
    if (!this.canAddQuestion()) return;
    this.questions.update((list) => [
      ...list,
      {
        id: null,
        question: '',
        options: [],
        allow_other: true,
        multi_select: false,
        guidance: '',
      },
    ]);
  }

  removeQuestion(index: number): void {
    this.questions.update((list) => list.filter((_, i) => i !== index));
    this.optionDrafts.update((drafts) => {
      const next: Record<number, string> = {};
      for (const [k, v] of Object.entries(drafts)) {
        const key = Number(k);
        if (key < index) next[key] = v;
        else if (key > index) next[key - 1] = v;
      }
      return next;
    });
  }

  updateQuestionField(index: number, patch: Partial<QuestionSpec>): void {
    this.questions.update((list) =>
      list.map((item, i) => (i === index ? { ...item, ...patch } : item)),
    );
  }

  setOptionDraft(index: number, value: string): void {
    this.optionDrafts.update((drafts) => ({ ...drafts, [index]: value }));
  }

  onQuestionInput(index: number, event: Event): void {
    const target = event.target as HTMLInputElement | null;
    this.updateQuestionField(index, { question: target?.value ?? '' });
  }

  onGuidanceInput(index: number, event: Event): void {
    const target = event.target as HTMLInputElement | null;
    this.updateQuestionField(index, { guidance: target?.value ?? '' });
  }

  onOptionDraftInput(index: number, event: Event): void {
    const target = event.target as HTMLInputElement | null;
    this.setOptionDraft(index, target?.value ?? '');
  }

  addOption(index: number): void {
    const raw = (this.optionDrafts()[index] ?? '').trim();
    if (!raw) return;
    const current = this.questions()[index];
    if (!current) return;
    const exists = current.options.some((opt) => opt.toLowerCase() === raw.toLowerCase());
    if (!exists) {
      this.updateQuestionField(index, { options: [...current.options, raw] });
    }
    this.setOptionDraft(index, '');
  }

  removeOption(questionIndex: number, optionIndex: number): void {
    const current = this.questions()[questionIndex];
    if (!current) return;
    this.updateQuestionField(questionIndex, {
      options: current.options.filter((_, i) => i !== optionIndex),
    });
  }

  onLoadPreset(presetId: string): void {
    this.selectedPresetId.set(presetId);
    const preset = this.presets().find((p) => p.id === presetId);
    if (!preset) return;
    this.questions.set(
      preset.questions.map((q) => ({
        ...q,
        options: [...q.options],
      })),
    );
  }

  onDeleteSelectedPreset(): void {
    const id = this.selectedPresetId();
    if (!id) return;
    this.deletePreset.emit(id);
    this.selectedPresetId.set('');
  }

  submitSavePreset(): void {
    const name = this.presetNameControl.value.trim();
    const validQuestions = this.questions().filter((q) => q.question.trim().length >= 3);
    if (name.length < 2 || validQuestions.length === 0) return;
    this.savePreset.emit({
      name,
      description: this.presetDescControl.value.trim(),
      questions: validQuestions,
    });
    this.presetNameControl.setValue('');
    this.presetDescControl.setValue('');
    this.showSaveRow.set(false);
  }
}
