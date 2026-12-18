import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { vi } from 'vitest';
import { ResearchFocusItem } from '../../core/models/paper.model';
import { ApiClient } from '../../core/services/api-client';
import { ResearchFocuses } from './research-focuses';

describe('ResearchFocuses', () => {
  it('displays focuses, creates one via Reactive Forms, and toggles active state', async () => {
    const initial: ResearchFocusItem[] = [
      { id: 'crop-stress', title: 'Crop Stress', description: 'Heat and drought', active: true },
    ];
    const getResearchFocuses = vi.fn(() => of({ focuses: initial, updated_at: '2026-01-01' }));
    const addResearchFocus = vi.fn((title: string, description: string) =>
      of({
        focuses: [...initial, { id: 'soil-carbon', title, description, active: true }],
        updated_at: '2026-01-02',
      }),
    );
    const setResearchFocusActive = vi.fn((id: string, active: boolean) =>
      of({
        focuses: initial.map((f) => (f.id === id ? { ...f, active } : f)),
        updated_at: '2026-01-03',
      }),
    );

    await TestBed.configureTestingModule({
      imports: [ResearchFocuses],
      providers: [
        {
          provide: ApiClient,
          useValue: {
            getResearchFocuses,
            addResearchFocus,
            setResearchFocusActive,
            deleteResearchFocus: vi.fn(),
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(ResearchFocuses);
    fixture.detectChanges();
    await fixture.whenStable();

    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('Crop Stress');

    const titleInput = compiled.querySelector('input[formControlName="title"]') as HTMLInputElement;
    titleInput.value = 'Soil Carbon';
    titleInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    const form = compiled.querySelector('form.focus-form') as HTMLFormElement;
    form.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    await fixture.whenStable();

    expect(addResearchFocus).toHaveBeenCalledWith('Soil Carbon', '');

    // Toggle active state using the component handler bound to mat-slide-toggle
    const component = fixture.componentInstance;
    component.toggleFocusActive(initial[0], false);
    fixture.detectChanges();
    await fixture.whenStable();

    expect(setResearchFocusActive).toHaveBeenCalledWith('crop-stress', false);
    expect(compiled.querySelector('.focus-card.is-inactive')).toBeTruthy();
  });
});
