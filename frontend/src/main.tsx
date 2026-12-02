import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import AuthGate from './AuthGate';
import './styles.css';
import './workflow.css';
import './product/product.css';
import './workbench.css';
import './theme.css';
import { initReveal } from './ui/reveal';
import { initTheme } from './ui/theme';

initTheme();
initReveal();

createRoot(document.getElementById('root')!).render(
  <StrictMode><AuthGate /></StrictMode>,
);
