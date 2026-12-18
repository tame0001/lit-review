import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatAutocompleteSelectedEvent } from '@angular/material/autocomplete';
import { provideRouter } from '@angular/router';
import { Subject, of } from 'rxjs';
import { vi } from 'vitest';
import { CitationScreenResponse, PaperSummary } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { CitationFinder } from './citation-finder';

describe('CitationFinder', () => {
  const samplePaper: PaperSummary = {
    key: 'K_MANUAL',
    version: 1,
    citekey: 'manual2024',
    title: 'Manual Addition Without User Notes',
    authors: ['Grace Hopper'],
    author_short: 'Hopper',
    year: 2024,
    doi: null,
    publication: null,
    tags: [],
    collections: [],
    has_obsidian_note: true,
    status: 'unread',
    relevance_score: 30,
    priority_score: 55,
    manual_bonus: 0,
    llm_analyzed: true,
    llm_analyzed_at: '2026-01-01',
    llm_source: 'abstract',
    scite_total_citations: 4,
  };

  it('preloads up to 10000 papers, avoids misleading Has Notes on manual add, and guards concurrent verify/screen', async () => {
    const syncVersion = signal(0);
    const getPapers = vi.fn(() => of([samplePaper]));
    const screenSubject = new Subject<CitationScreenResponse>();
    const screenCitations = vi.fn(() => screenSubject.asObservable());
    const verifyCitations = vi.fn(() =>
      of({
        claim: 'Test claim',
        papers_verified: 1,
        not_found: [],
        results: [],
      }),
    );

    await TestBed.configureTestingModule({
      imports: [CitationFinder],
      providers: [
        provideRouter([]),
        {
          provide: ApiClient,
          useValue: {
            syncVersion,
            getPapers,
            screenCitations,
            verifyCitations,
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(CitationFinder);
    const component = fixture.componentInstance;
    fixture.detectChanges();
    await fixture.whenStable();

    expect(getPapers).toHaveBeenCalledWith({ limit: 10000 });

    // Manually adding a paper sets has_notes to false instead of guessing from has_obsidian_note
    component.onAddPaperSelected({
      option: { value: samplePaper },
    } as unknown as MatAutocompleteSelectedEvent);
    fixture.detectChanges();

    const manualCandidate = component.candidates().find((c) => c.key === 'K_MANUAL');
    expect(manualCandidate).toBeTruthy();
    expect(manualCandidate?.has_notes).toBe(false);

    // Candidate link includes ?key= query param
    const compiled = fixture.nativeElement as HTMLElement;
    const link = compiled.querySelector('a.paper-link') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toContain('key=K_MANUAL');

    // Concurrent verify while screening is blocked
    component.claimControl.setValue('Heat waves reduce maize yield.');
    component.screenLibrary();
    expect(component.isScreening()).toBe(true);
    component.verifySelected();
    expect(verifyCitations).not.toHaveBeenCalled();

    screenSubject.complete();
    syncVersion.set(1);
    fixture.detectChanges();
    expect(getPapers).toHaveBeenCalledTimes(2);
  });
});
