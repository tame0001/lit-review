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
  ];

  it('loads data only once on init even when syncVersion > 0, and reloads on subsequent sync', async () => {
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

    // Filter using Reactive Form
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('Drought Monitoring');
    expect(compiled.textContent).toContain('Soil Moisture Inversion');

    const searchInput = compiled.querySelector('input[type="search"]') as HTMLInputElement;
    searchInput.value = 'drought';
    searchInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    expect(compiled.textContent).toContain('Drought Monitoring');
    expect(compiled.textContent).not.toContain('Soil Moisture Inversion');

    // Subsequent sync triggers reload
    syncVersion.set(3);
    fixture.detectChanges();
    await fixture.whenStable();

    expect(getPapers).toHaveBeenCalledTimes(2);
  });
});
