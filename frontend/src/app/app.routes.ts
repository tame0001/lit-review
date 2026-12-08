import { Routes } from '@angular/router';
import { PaperDetail } from './features/paper-detail/paper-detail';
import { ReadingQueue } from './features/reading-queue/reading-queue';
import { ResearchFocuses } from './features/research-focuses/research-focuses';

export const routes: Routes = [
  { path: '', component: ReadingQueue, title: 'Reading Queue — Lit Review' },
  {
    path: 'citations',
    loadComponent: () =>
      import('./features/citation-finder/citation-finder').then((m) => m.CitationFinder),
    title: 'Citation Finder — Lit Review',
  },
  { path: 'focuses', component: ResearchFocuses, title: 'Research Focuses — Lit Review' },
  { path: 'papers/:citekey', component: PaperDetail, title: 'Paper Detail — Lit Review' },
  { path: '**', redirectTo: '' },
];
