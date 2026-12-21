import { useEffect, useRef, type PointerEvent as ReactPointerEvent, type RefObject } from 'react';
import { animate, cleanInlineStyles, stagger, type AnimationParams, type JSAnimation, type Timeline } from 'animejs';

export type MotionTarget = HTMLElement | SVGElement;
export type MotionHandle = JSAnimation | Timeline;

const REDUCED_QUERY = '(prefers-reduced-motion: reduce)';

/** True when the browser allows motion; every helper skips animation when false. */
export function motionAllowed(): boolean {
  return typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && !window.matchMedia(REDUCED_QUERY).matches;
}

/**
 * Marks the document while JS motion is allowed so `ui/motion.css` can hand CSS
 * keyframe ownership to Anime.js. When the user prefers reduced motion the flag
 * is absent, JS helpers do nothing, and the existing reduced-motion CSS applies.
 */
export function initMotion(): void {
  if (typeof document === 'undefined' || typeof window.matchMedia !== 'function') return;
  const media = window.matchMedia(REDUCED_QUERY);
  const sync = () => {
    if (media.matches) delete document.documentElement.dataset.motion;
    else document.documentElement.dataset.motion = 'anime';
  };
  sync();
  media.addEventListener?.('change', sync);
}

export function motionTargets(nodes: ArrayLike<Element> | null | undefined): MotionTarget[] {
  if (!nodes) return [];
  return Array.from(nodes).filter((node): node is MotionTarget =>
    node instanceof HTMLElement || (typeof SVGElement !== 'undefined' && node instanceof SVGElement));
}

export function queryTargets(root: ParentNode | null | undefined, selector: string): MotionTarget[] {
  return root ? motionTargets(root.querySelectorAll(selector)) : [];
}

/** Stop a running animation and restore original inline styles (element returns to its CSS final state). */
export function pauseMotion(handle: MotionHandle | null | undefined): void {
  if (!handle) return;
  try {
    cleanInlineStyles(handle);
    handle.cancel();
  } catch { /* target may already be detached */ }
}

/** Caps a stagger step so large lists (e.g. restored history) finish within about 320ms. */
export function staggerStep(count: number, ideal = 45, max = 320): number {
  if (count <= 1) return 0;
  return Math.min(ideal, Math.round(max / (count - 1)));
}

export type RevealOptions = {
  opacityFrom?: number;
  x?: number;
  y?: number;
  duration?: number;
  delay?: number;
  stagger?: number;
  ease?: string;
};

/** Restrained fade + short translate entrance; inline styles are cleaned on completion. */
export function revealElements(targets: MotionTarget[], options: RevealOptions = {}): JSAnimation | undefined {
  if (!targets.length || !motionAllowed()) return undefined;
  const params: AnimationParams = {
    opacity: [options.opacityFrom ?? 0, 1],
    y: [options.y ?? 8, 0],
    duration: options.duration ?? 320,
    delay: options.stagger && options.stagger > 0 && options.delay ? stagger(options.stagger, { start: options.delay }) : options.stagger && options.stagger > 0 ? stagger(options.stagger) : (options.delay ?? 0),
    ease: options.ease ?? 'outCubic',
    onComplete: (self: JSAnimation) => { cleanInlineStyles(self); },
  };
  if (options.x !== undefined) params.x = [options.x, 0];
  return animate(targets, params);
}

/**
 * Stagger-reveals nodes matching `selector` inside `rootRef` whenever `trigger`
 * changes. Elements are tracked with a WeakSet so async data and filter changes
 * only animate nodes that actually mounted; nothing replays on streaming deltas.
 * Animations are cleaned up when the component unmounts.
 */
export function useRevealIn<T extends HTMLElement>(
  rootRef: RefObject<T | null>,
  trigger: unknown,
  selector: string,
  options: RevealOptions = {},
) {
  const seen = useRef<WeakSet<Element>>(new WeakSet());
  const entries = useRef<{ handle?: JSAnimation; nodes: MotionTarget[] }[]>([]);
  useEffect(() => {
    const container = rootRef.current;
    if (!container || !motionAllowed()) return;
    const fresh = queryTargets(container, selector).filter(node => !seen.current.has(node));
    if (!fresh.length) return;
    fresh.forEach(node => seen.current.add(node));
    const animation = revealElements(fresh, { ...options, stagger: options.stagger === undefined ? undefined : staggerStep(fresh.length, options.stagger) });
    entries.current.push({ handle: animation, nodes: fresh });
  }, [trigger, selector]);
  useEffect(() => () => {
    entries.current.forEach(entry => {
      pauseMotion(entry.handle);
      entry.nodes.forEach(node => seen.current.delete(node));
    });
    entries.current = [];
  }, []);
}

/** Lightweight page switch entrance for a root main element. */
export function usePageEnter<T extends HTMLElement>(ref: RefObject<T | null>, key: unknown = 'mount'): void {
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const animation = revealElements([element], { y: 6, duration: 280, ease: 'outCubic' });
    return () => pauseMotion(animation);
  }, [key]);
}

/** Small press feedback for primary buttons (hover feedback stays in CSS). */
export function pressFeedback(event: ReactPointerEvent<HTMLElement>): void {
  if (event.button !== 0 || !motionAllowed()) return;
  const element = event.currentTarget;
  animate(element, {
    scale: [1, 0.975, 1],
    duration: 200,
    ease: 'outQuad',
    onComplete: (self: JSAnimation) => { cleanInlineStyles(self); },
  });
}

/** Open transition for native <dialog> elements; closing stays immediate for keyboard/Esc flows. */
export function dialogOpenMotion(dialog: HTMLElement | null | undefined, mode: 'side' | 'center' | 'fade' = 'center'): JSAnimation | undefined {
  if (!dialog || !motionAllowed()) return undefined;
  const common = { duration: mode === 'side' ? 280 : 220, ease: 'outCubic', onComplete: (self: JSAnimation) => { cleanInlineStyles(self); } };
  const params: AnimationParams = mode === 'side'
    ? { ...common, opacity: [0, 1], x: [24, 0] }
    : mode === 'fade' ? { ...common, opacity: [0, 1] } : { ...common, opacity: [0, 1], y: [8, 0] };
  return animate(dialog, params);
}