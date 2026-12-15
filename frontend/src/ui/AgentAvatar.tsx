import { useId } from 'react';

export default function AgentAvatar({ size = 28, className = '', title }: { size?: number; className?: string; title?: string }) {
  const raw = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const bg = `agent-bg-${raw}`;
  const body = `agent-body-${raw}`;
  return <svg
    width={size} height={size} viewBox="0 0 64 64" className={`agent-avatar ${className}`}
    role={title ? 'img' : undefined} aria-label={title} aria-hidden={title ? undefined : true} focusable="false"
  >
    <defs>
      <linearGradient id={bg} x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stopColor="#e7ebff" />
        <stop offset="1" stopColor="#e2f4ff" />
      </linearGradient>
      <linearGradient id={body} x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stopColor="#5d6be2" />
        <stop offset="1" stopColor="#3f4fd0" />
      </linearGradient>
    </defs>
    <rect width="64" height="64" rx="18" fill={`url(#${bg})`} />
    <circle cx="52" cy="13" r="3" fill="#fbbf24" />
    <circle cx="13" cy="17" r="2" fill="#93c5fd" opacity=".9" />
    <path d="M8 64c1-10 9.6-16 24-16s23 6 24 16z" fill={`url(#${body})`} />
    <path d="M25 49c2.2 2.6 4.6 3.9 7 3.9s4.8-1.3 7-3.9" fill="none" stroke="#dbe2ff" strokeWidth="2.2" strokeLinecap="round" />
    <path d="M17 30v-4a15 15 0 0 1 30 0v4" fill="none" stroke="#3b4bc9" strokeWidth="3.2" strokeLinecap="round" />
    <rect x="10.5" y="26" width="8.5" height="13" rx="4.2" fill="#3b4bc9" />
    <rect x="45" y="26" width="8.5" height="13" rx="4.2" fill="#3b4bc9" />
    <rect x="18.5" y="17" width="27" height="28" rx="13" fill="#ffffff" stroke="#c9d2f5" strokeWidth="1.6" />
    <circle cx="27.2" cy="29.5" r="2.5" fill="#1f2a44" />
    <circle cx="36.8" cy="29.5" r="2.5" fill="#1f2a44" />
    <circle cx="28" cy="28.6" r=".85" fill="#ffffff" />
    <circle cx="37.6" cy="28.6" r=".85" fill="#ffffff" />
    <circle cx="23.6" cy="34.4" r="2" fill="#ffd1d8" />
    <circle cx="40.4" cy="34.4" r="2" fill="#ffd1d8" />
    <path d="M28.2 35c1.3 1.5 2.5 2.2 3.8 2.2s2.5-.7 3.8-2.2" fill="none" stroke="#1f2a44" strokeWidth="1.8" strokeLinecap="round" />
    <path d="M49.2 37.5c0 5-4 7.5-8.4 7.5" fill="none" stroke="#3b4bc9" strokeWidth="2.1" strokeLinecap="round" />
    <circle cx="39.8" cy="45" r="2.4" fill="#3b4bc9" />
  </svg>;
}
