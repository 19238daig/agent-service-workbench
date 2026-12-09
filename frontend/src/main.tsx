import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import AuthGate from './AuthGate';
import './tokens.css';
import './styles.css';
import './workflow.css';
import './product/product.css';
import './auth.css';
import './theme.css';
import { initTheme } from './ui/theme';

initTheme();

createRoot(document.getElementById('root')!).render(
  <StrictMode><AuthGate /></StrictMode>,
);
