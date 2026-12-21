export type Theme = 'light';

export function initTheme() {
  document.documentElement.dataset.theme = 'light';
  document.documentElement.style.colorScheme = 'light';
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (meta) meta.content = '#f1f5fb';
  try { localStorage.removeItem('smartcs.theme'); } catch { /* restricted storage */ }
}
