import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { vi } from 'vitest';
import { PaperSummary } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { ReadingQueue } from './reading-queue';

describe('ReadingQueue', () => {
  const samplePapers: PaperSummary[] = [
    {
      key: 'K1',
      version: 1,
      citekey: 'smith2024',
      title: 'Drought Monitoring via Hyperspectral Sensing',
      authors: ['Alice Smith'],
      author_short: 'Smith',
      year: 2024,
      doi: '10.1000/1',
      publication: 'Remote Sensing',
      tags: ['drought'],
      collections: ['C1'],
      has_obsidian_note: true,
      status: 'unread',
      relevance_score: 40,
      priority_score: 80,
      manual_bonus: 5,
      llm_analyzed: true,
      llm_analyzed_at: '2026-01-01',
      llm_source: 'full-text',
      scite_total_citations: 12,
    },
    {
      key: 'K2',
      version: 1,
      citekey: 'jones2023',
      title: 'Soil Moisture Inversion',
      authors: ['Bob Jones'],
      author_short: 'Jones',
      year: 2023,
      doi: '10.1000/2',
      publication: 'Sensors',
      tags: ['soil'],
      collections: ['C1'],
      has_obsidian_note: false,
      status: 'unread',
      relevance_score: 20,
      priority_score: 45,
      manual_bonus: 0,
      llm_analyzed: false,
      llm_analyzed_at: null,
      llm_source: 'neither',
      scite_total_citations: 2,
    },
    {
      key: 'K3',
      version: 1,
      citekey: 'lee2025',
      title: 'Thermal Imaging Benchmarks',
      authors: ['C. Lee'],
      author_short: 'Lee',
      year: 2025,
      doi: '10.1000/3',
      publication: 'IEEE',
      tags: ['thermal'],
      collections: ['C1'],
      has_obsidian_note: true,
      status: 'unread',
      relevance_score: 30,
      priority_score: 62,
      manual_bonus: 0,
      llm_analyzed: true,
      llm_analyzed_at: '2026-01-01',
      llm_source: 'abstract',
      scite_total_citations: 5,
    },
  ];

  it('renders filter-reactive 7-bucket distribution, supports multi-select filtering, and reloads on sync', async () => {
    const syncVersion = signal(2);
    const getCollections = vi.fn(() => of([{ key: 'C1', name: 'Crops', parent_key: null }]));
    const getPapers = vi.fn(() => of(samplePapers));

    await TestBed.configureTestingModule({
      imports: [ReadingQueue],
      providers: [
        provideRouter([]),
        {
          provide: ApiClient,
          useValue: {
            syncVersion,
            getCollections,
            getPapers,
            updateManualBonus: vi.fn(),
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(ReadingQueue);
    fixture.detectChanges();
    await fixture.whenStable();

    expect(getCollections).toHaveBeenCalledTimes(1);
    expect(getPapers).toHaveBeenCalledTimes(1);

    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('.kpi-card')).toBeNull();
    expect(compiled.querySelector('.distribution-stats')).toBeNull();
    expect(compiled.querySelector('.dist-legend')).toBeNull();
    expect(compiled.querySelector('.dist-bar')?.textContent?.trim()).toBe('');

    const segments = Array.from(compiled.querySelectorAll<HTMLButtonElement>('.dist-segment'));
    expect(segments.map((s) => s.getAttribute('aria-label'))).toEqual([
      'Score 40–49: 1 paper',
      'Score 60–69: 1 paper',
      'Score 80+: 1 paper',
    ]);

    const unanalyzedLink = compiled.querySelector('a.unanalyzed-link');
    expect(unanalyzedLink?.textContent?.trim()).toBe('1 unanalyzed');
    expect(unanalyzedLink?.getAttribute('href')).toBe('/focuses');

    // Multi-select two segments (40–49 and 80+) -> shows Jones and Smith, hides Lee
    segments[0].click();
    segments[2].click();
    fixture.detectChanges();

    expect(compiled.querySelector('table')?.textContent).toContain('Drought Monitoring');
    expect(compiled.querySelector('table')?.textContent).toContain('Soil Moisture Inversion');
    expect(compiled.querySelector('table')?.textContent).not.toContain('Thermal Imaging');

    const clearBtn = Array.from(compiled.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Clear buckets (2)'),
    );
    expect(clearBtn).toBeTruthy();
    clearBtn?.click();
    fixture.detectChanges();
    expect(compiled.querySelector('table')?.textContent).toContain('Thermal Imaging');

    // Filter using Reactive Form -> distribution updates dynamically
    const searchInput = compiled.querySelector('input[type="search"]') as HTMLInputElement;
    searchInput.value = 'drought';
    searchInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    const filteredSegments = Array.from(compiled.querySelectorAll('.dist-segment'));
    expect(filteredSegments.map((s) => s.getAttribute('aria-label'))).toEqual([
      'Score 80+: 1 paper',
    ]);
    expect(compiled.querySelector('table')?.textContent).toContain('Drought Monitoring');
    expect(compiled.querySelector('table')?.textContent).not.toContain('Soil Moisture Inversion');

    // Subsequent sync triggers reload
    syncVersion.set(3);
    fixture.detectChanges();
    await fixture.whenStable();

    expect(getPapers).toHaveBeenCalledTimes(2);
  });
});
