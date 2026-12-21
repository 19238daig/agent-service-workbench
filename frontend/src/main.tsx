import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import AuthGate from './AuthGate';
import './tokens.css';
import './styles.css';
import './workflow.css';
import './product/product.css';
import './auth.css';
import './theme.css';
import './ui/motion.css';
import './ui/upgrade.css';
import { initMotion } from './ui/motion';
import { initTheme } from './ui/theme';

initTheme();
initMotion();

createRoot(document.getElementById('root')!).render(
  <StrictMode><AuthGate /></StrictMode>,
);
