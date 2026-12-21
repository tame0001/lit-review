import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { ClaimCheckResponse, PaperSummary } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { ClaimChecker } from './claim-checker';

describe('ClaimChecker', () => {
  const readPaper: PaperSummary = {
    key: 'R1',
    version: 1,
    citekey: 'smith2025',
    title: 'Hyperspectral Nitrogen Detection',
    authors: ['Smith, A.'],
    author_short: 'Smith',
    year: 2025,
    doi: '10.1000/hs.1',
    publication: 'Remote Sensing',
    tags: [],
    collections: [],
    has_obsidian_note: true,
    status: 'read',
    relevance_score: 50,
    priority_score: 80,
    manual_bonus: 0,
    llm_analyzed: true,
    llm_analyzed_at: '2025-01-01T00:00:00Z',
    llm_source: 'full-text',
    scite_total_citations: 12,
  };

  const mockResponse: ClaimCheckResponse = {
    claim: 'UAV hyperspectral outperforms RGB.',
    papers_checked: 2,
    not_found: [],
    unread_rejected: [],
    skipped_no_pdf: ['nopdf2024'],
    warnings: [],
    results: [
      {
        key: 'R1',
        citekey: 'smith2025',
        title: 'Hyperspectral Nitrogen Detection',
        authors: ['Smith, A.'],
        year: 2025,
        has_notes: true,
        pdf_truncated: true,
        rating: 3,
        rating_label: 'Strongly Supports',
        reasoning: 'Direct controlled field trial confirming claim.',
        excerpts: [
          {
            quote: 'Hyperspectral indices achieved R2 = 0.91 vs 0.64 for RGB.',
            page: 'p. 6',
            section: 'Results',
            source: 'full-text',
            relevance_note: 'Primary quantitative finding.',
          },
        ],
      },
      {
        key: 'R2',
        citekey: 'doe2024',
        title: 'Counter Example Study',
        authors: ['Doe, B.'],
        year: 2024,
        has_notes: false,
        pdf_truncated: false,
        rating: -2,
        rating_label: 'Moderately Contradicts',
        reasoning: 'Found no significant gain in cloudy plots.',
        excerpts: [],
      },
    ],
  };

  it('loads only read papers, submits claim check, and renders verdicts and warnings', async () => {
    const apiMock = {
      syncVersion: signal(0),
      getPapers: vi.fn().mockReturnValue(of([readPaper])),
      checkClaim: vi.fn().mockReturnValue(of(mockResponse)),
    };

    await TestBed.configureTestingModule({
      imports: [ClaimChecker],
      providers: [provideRouter([]), { provide: ApiClient, useValue: apiMock }],
    }).compileComponents();

    const fixture = TestBed.createComponent(ClaimChecker);
    const component = fixture.componentInstance;
    fixture.detectChanges();

    expect(apiMock.getPapers).toHaveBeenCalledWith({ status: 'read', limit: 2000 });

    component.claimControl.setValue('UAV hyperspectral outperforms RGB.');
    component.selectedPapers.set([readPaper]);
    component.runCheck();
    fixture.detectChanges();

    expect(apiMock.checkClaim).toHaveBeenCalledWith('UAV hyperspectral outperforms RGB.', ['R1']);

    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('+3');
    expect(text).toContain('Strongly Supports');
    expect(text).toContain('-2');
    expect(text).toContain('Moderately Contradicts');
    expect(text).toContain('PDF truncated');
    expect(text).toContain('nopdf2024');
    expect(text).toContain('Hyperspectral indices achieved R2 = 0.91 vs 0.64 for RGB.');
  });
});
