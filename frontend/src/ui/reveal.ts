/**
 * Scroll reveal with a MutationObserver so asynchronously rendered cards
 * (tickets, jobs, knowledge documents) participate too.
 */
let started = false;

function revealAll() {
  document.querySelectorAll<HTMLElement>('[data-reveal]').forEach(node => node.classList.add('is-revealed'));
}

export function initReveal() {
  if (started || typeof window === 'undefined') return;
  started = true;
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  const root = document.documentElement;
  root.classList.add('reveal-ready');

  if (!('IntersectionObserver' in window)) {
    revealAll();
    root.classList.remove('reveal-ready');
    return;
  }

  const seen = new WeakSet<Element>();
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.classList.add('is-revealed');
      observer.unobserve(entry.target);
    }
  }, { threshold: 0.08, rootMargin: '0px 0px -6% 0px' });

  const observe = (node: Element) => {
    if (seen.has(node)) return;
    seen.add(node);
    if (node.classList.contains('is-revealed')) return;
    observer.observe(node);
  };
  const scan = (scope: ParentNode) => {
    if (scope instanceof Element && scope.matches('[data-reveal]')) observe(scope);
    scope.querySelectorAll?.('[data-reveal]').forEach(observe);
  };

  scan(document);
  const mutations = new MutationObserver(records => {
    for (const record of records) {
      for (const added of record.addedNodes) {
        if (added instanceof Element) scan(added);
      }
    }
  });
  mutations.observe(document.body, { childList: true, subtree: true });

  // Never leave above-the-fold content transparent if an observer callback is delayed.
  requestAnimationFrame(() => {
    document.querySelectorAll<HTMLElement>('[data-reveal]:not(.is-revealed)').forEach(node => {
      const box = node.getBoundingClientRect();
      if (box.top < innerHeight && box.bottom > 0) node.classList.add('is-revealed');
    });
  });
}
