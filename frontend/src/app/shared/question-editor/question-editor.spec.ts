import { TestBed } from '@angular/core/testing';
import { QaPresetItem } from '../../core/models/paper.model';
import { QuestionEditor } from './question-editor';

describe('QuestionEditor', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [QuestionEditor],
    }).compileComponents();
  });

  it('adds, edits options, removes questions, and loads presets', () => {
    const fixture = TestBed.createComponent(QuestionEditor);
    const component = fixture.componentInstance;

    const presets: QaPresetItem[] = [
      {
        id: 'review-check',
        name: 'Review Check',
        description: 'Preset',
        questions: [
          {
            id: 'q1',
            question: 'What is the study type?',
            options: ['Systematic Review', 'Scoping Review'],
            allow_other: true,
            multi_select: false,
            guidance: '',
          },
        ],
      },
    ];
    fixture.componentRef.setInput('presets', presets);
    fixture.detectChanges();

    component.addQuestion();
    expect(component.questions().length).toBe(1);

    component.setOptionDraft(0, 'Empirical Study');
    component.addOption(0);
    expect(component.questions()[0].options).toEqual(['Empirical Study']);

    // Duplicate option (case-insensitive) ignored
    component.setOptionDraft(0, 'empirical study');
    component.addOption(0);
    expect(component.questions()[0].options).toEqual(['Empirical Study']);

    component.onLoadPreset('review-check');
    expect(component.questions().length).toBe(1);
    expect(component.questions()[0].question).toBe('What is the study type?');
    expect(component.questions()[0].options).toEqual(['Systematic Review', 'Scoping Review']);

    component.removeQuestion(0);
    expect(component.questions().length).toBe(0);
  });
});
