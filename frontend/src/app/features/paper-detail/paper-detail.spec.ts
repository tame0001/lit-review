import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';
import { BehaviorSubject, of } from 'rxjs';
import { vi } from 'vitest';
import { ApiClient } from '../../core/services/api-client';
import { PaperDetail } from './paper-detail';

describe('PaperDetail', () => {
  it('resets itemKey across route changes and renders highlights, labels, wikilinks, and subheadings cleanly', async () => {
    const paramMap$ = new BehaviorSubject(convertToParamMap({ citekey: 'paperA' }));
    const queryParamMap$ = new BehaviorSubject(convertToParamMap({ key: 'KEY_A' }));

    const markdownBody = [
      '> [!ABSTRACT]',
      '> Drought impacts yield.',
      '',
      '## 🔬 Methods',
      '- **Tags/Models**: [[Hyperspectral]], `CNN`',
      '',
      '## 💡 Key Findings',
      '- 🟡 *"Yield dropped by 15% under heat stress"* ([p. 4](zotero://open-pdf/library/items/PDF1?page=4))',
      '',
      '## 📝 My Personal Reading Notes',
      'Line one of personal note.',
      'Line two same paragraph.',
      '',
      '## Meeting Subheading',
      'Follow up next week.',
    ].join('\n');

    const getPaperDetail = vi.fn((citekey: string) =>
      of({
        citekey,
        zotero_key: citekey === 'paperB' ? 'KEY_B' : 'KEY_A',
        metadata: {
          title: `Title for ${citekey}`,
          authors: ['Ada Lovelace'],
          year: 2025,
          status: 'unread',
          priority_score: 72,
          manual_bonus: 0,
        },
        content: markdownBody,
        path: `/vault/@${citekey}.md`,
      }),
    );
    const getPapers = vi.fn(() => of([]));

    await TestBed.configureTestingModule({
      imports: [PaperDetail],
      providers: [
        provideRouter([]),
        {
          provide: ActivatedRoute,
          useValue: {
            paramMap: paramMap$.asObservable(),
            queryParamMap: queryParamMap$.asObservable(),
          },
        },
        {
          provide: ApiClient,
          useValue: {
            getPaperDetail,
            getPapers,
            updateManualBonus: vi.fn(),
            updatePaperStatus: vi.fn(),
            syncPaper: vi.fn(),
            analyzePaper: vi.fn(),
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(PaperDetail);
    fixture.detectChanges();
    await fixture.whenStable();

    const compiled = fixture.nativeElement as HTMLElement;
    // Rendered italicized highlight text without raw * delimiters
    const emText = Array.from(compiled.querySelectorAll('em')).map((el) => el.textContent);
    expect(emText).toContain('"Yield dropped by 15% under heat stress"');
    // Wikilink and colon-outside-bold label parsed properly
    expect(compiled.querySelector('.wikilink')?.textContent).toBe('Hyperspectral');
    expect(compiled.querySelector('.inline-code')?.textContent).toBe('CNN');
    expect(compiled.textContent).toContain('Tags/Models:');
    // Personal-note subheading stays inside the Personal Notes section instead of starting a new card
    expect(compiled.querySelector('.entry-subheading')?.textContent).toContain(
      'Meeting Subheading',
    );
    const sectionHeadings = Array.from(compiled.querySelectorAll('.section-heading')).map((el) =>
      el.textContent?.trim(),
    );
    expect(sectionHeadings).not.toContain('Meeting Subheading');
    // Neither load needed fallback getPapers() because key/zotero_key existed
    expect(getPapers).not.toHaveBeenCalled();

    // Navigate to paperB without ?key= query param and ensure KEY_A does not stick
    queryParamMap$.next(convertToParamMap({}));
    paramMap$.next(convertToParamMap({ citekey: 'paperB' }));
    fixture.detectChanges();
    await fixture.whenStable();

    expect(getPaperDetail).toHaveBeenCalledWith('paperB');
    expect(getPapers).not.toHaveBeenCalled();
  });
});
