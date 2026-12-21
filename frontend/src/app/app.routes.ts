import { Routes } from '@angular/router';

export const routes: Routes = [
  {
    path: '',
    loadComponent: () =>
      import('./features/reading-queue/reading-queue').then((m) => m.ReadingQueue),
    title: 'Reading Queue — Lit Review',
  },
  {
    path: 'citations',
    loadComponent: () =>
      import('./features/citation-finder/citation-finder').then((m) => m.CitationFinder),
    title: 'Citation Finder — Lit Review',
  },
  {
    path: 'claim-checker',
    loadComponent: () =>
      import('./features/claim-checker/claim-checker').then((m) => m.ClaimChecker),
    title: 'Claim Checker — Lit Review',
  },
  {
    path: 'scoping-review',
    loadComponent: () =>
      import('./features/scoping-review/scoping-review').then((m) => m.ScopingReview),
    title: 'Scoping Review — Lit Review',
  },
  {
    path: 'focuses',
    loadComponent: () =>
      import('./features/research-focuses/research-focuses').then((m) => m.ResearchFocuses),
    title: 'Research Focuses — Lit Review',
  },
  {
    path: 'papers/:citekey',
    loadComponent: () => import('./features/paper-detail/paper-detail').then((m) => m.PaperDetail),
    title: 'Paper Detail — Lit Review',
  },
  { path: '**', redirectTo: '' },
];
