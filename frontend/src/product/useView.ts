import { useCallback, useEffect, useState } from 'react';
export type View = 'chat' | 'orders' | 'tickets' | 'support' | 'knowledge' | 'performance' | 'overview' | 'self-service' | 'memory';
export function useView(role: string) {
  const allowed = useCallback((value: string): View => {
    if (value === 'tickets' || value === 'chat' || value === 'orders' || value === 'memory') return value;
    if (value === 'self-service' && role === 'customer') return 'self-service';
    if (value === 'support' && role !== 'customer') return 'support';
    if ((value === 'knowledge' || value === 'performance' || value === 'overview') && role === 'admin') return value;
    return 'chat';
  }, [role]);
  const parse = useCallback(() => {
    const segment = (location.hash.replace(/^#\/?/, '').split(/[/?]/)[0]) || 'chat';
    return allowed(segment);
  }, [allowed]);
  const [view, setView] = useState<View>(parse);
  const [hash, setHash] = useState(location.hash);
  const navigate = useCallback((next: View) => {
    const value = allowed(next);
    if (location.hash !== '#/' + value) history.pushState(null, '', '#/' + value);
    setView(value); setHash(location.hash);
  }, [allowed]);
  useEffect(() => {
    const update = () => { setView(parse()); setHash(location.hash); };
    window.addEventListener('popstate', update);
    window.addEventListener('hashchange', update);
    return () => { window.removeEventListener('popstate', update); window.removeEventListener('hashchange', update); };
  }, [parse]);
  return { view, navigate, hash };
}
