import { useCallback, useState } from 'react';

export type Theme = 'light' | 'dark';
const STORAGE_KEY = 'smartcs.theme';

function paintMeta(theme: Theme) {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (meta) meta.content = theme === 'dark' ? '#08090a' : '#fbfbfc';
}

export function initTheme() {
  let theme: Theme = 'dark';
  try {
    if (localStorage.getItem(STORAGE_KEY) === 'light') theme = 'light';
  } catch { /* Private mode may not expose storage. */ }
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme;
  paintMeta(theme);
}

export function useTheme() {
  const [theme, setTheme] = useState<Theme>(() => document.documentElement.dataset.theme === 'light' ? 'light' : 'dark');
  const apply = useCallback((next: Theme) => {
    setTheme(next);
    document.documentElement.dataset.theme = next;
    document.documentElement.style.colorScheme = next;
    try { localStorage.setItem(STORAGE_KEY, next); } catch { /* Keep the in-memory choice. */ }
    paintMeta(next);
  }, []);
  return { theme, toggle: () => apply(theme === 'dark' ? 'light' : 'dark') };
}
