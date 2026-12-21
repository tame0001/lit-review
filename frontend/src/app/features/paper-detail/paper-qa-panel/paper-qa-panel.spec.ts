import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { PaperAskResponse, QaPresetItem } from '../../../core/models/paper.model';
import { ApiClient } from '../../../core/services/api-client';
import { formatAnswersAsMarkdown, PaperQaPanel } from './paper-qa-panel';

describe('PaperQaPanel', () => {
  const samplePreset: QaPresetItem = {
    id: 'review-check',
    name: 'Review Check',
    description: 'Check reviews',
    questions: [
      {
        id: 'q1',
        question: 'What is the study type?',
        options: ['Systematic Review', 'Empirical Study'],
        allow_other: true,
        multi_select: false,
        guidance: '',
      },
    ],
  };

  const mockAskResponse: PaperAskResponse = {
    key: 'K1',
    citekey: 'smith2025',
    title: 'Sample Paper',
    evidence_source: 'abstract',
    pdf_truncated: true,
    warnings: ['Could not read PDF full text'],
    answers: [
      {
        question_id: 'q1',
        question: 'What is the study type?',
        answer: 'Systematic Review',
        selected_options: ['Systematic Review'],
        status: 'found',
        quote: 'We conducted a systematic review of 42 studies.',
        page: null,
        source: 'abstract',
      },
      {
        question_id: 'q2',
        question: 'What is the participant age?',
        answer: 'Not reported',
        selected_options: [],
        status: 'not_reported',
        quote: null,
        page: null,
        source: 'abstract',
      },
    ],
  };

  it('loads presets lazily, runs Q&A, renders abstract banner, and resets on citekey change', async () => {
    const apiMock = {
      getQaPresets: vi.fn().mockReturnValue(of({ presets: [samplePreset], updated_at: '' })),
      upsertQaPreset: vi.fn().mockReturnValue(of({ presets: [samplePreset], updated_at: '' })),
      deleteQaPreset: vi.fn().mockReturnValue(of({ presets: [], updated_at: '' })),
      askPaper: vi.fn().mockReturnValue(of(mockAskResponse)),
    };

    await TestBed.configureTestingModule({
      imports: [PaperQaPanel],
      providers: [{ provide: ApiClient, useValue: apiMock }],
    }).compileComponents();

    const fixture = TestBed.createComponent(PaperQaPanel);
    const component = fixture.componentInstance;
    fixture.componentRef.setInput('citekey', 'smith2025');
    fixture.detectChanges();

    // Collapsed by default: presets not fetched yet
    expect(apiMock.getQaPresets).not.toHaveBeenCalled();

    component.onPanelOpened();
    fixture.detectChanges();
    expect(apiMock.getQaPresets).toHaveBeenCalledTimes(1);
    expect(component.presets()).toEqual([samplePreset]);

    component.questions.set(samplePreset.questions);
    component.runAsk();
    fixture.detectChanges();

    expect(apiMock.askPaper).toHaveBeenCalledWith('smith2025', samplePreset.questions);
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('Abstract only');
    expect(text).toContain('PDF truncated');
    expect(text).toContain('Found');
    expect(text).toContain('Not reported');
    expect(text).toContain('We conducted a systematic review of 42 studies.');

    // Save/delete preset wiring
    component.onSavePreset({
      name: 'Review Check',
      description: 'Updated',
      questions: samplePreset.questions,
    });
    expect(apiMock.upsertQaPreset).toHaveBeenCalledTimes(1);
    component.onDeletePreset('review-check');
    expect(apiMock.deleteQaPreset).toHaveBeenCalledWith('review-check');
    expect(component.presets()).toEqual([]);

    // Navigating to another paper clears askResult while keeping questions
    fixture.componentRef.setInput('citekey', 'doe2024');
    fixture.detectChanges();
    expect(component.askResult()).toBeNull();
    expect(component.questions().length).toBe(1);
  });

  it('formats Q&A answers as clean Markdown', () => {
    const md = formatAnswersAsMarkdown({
      ...mockAskResponse,
      evidence_source: 'full-text',
      pdf_truncated: false,
      answers: [
        {
          question_id: 'q1',
          question: 'How many studies?',
          answer: '42 studies',
          selected_options: [],
          status: 'found',
          quote: '42 studies were included.',
          page: 'p. 4',
          source: 'full-text',
        },
      ],
    });
    expect(md).toContain('### Paper Q&A — @smith2025 (full-text)');
    expect(md).toContain('**How many studies?**');
    expect(md).toContain('Answer (found): 42 studies');
    expect(md).toContain('> "42 studies were included." (p. 4)');
  });
});
