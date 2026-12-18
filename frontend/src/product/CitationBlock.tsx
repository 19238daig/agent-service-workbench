import { useState, type ReactNode } from 'react';
import type { Citation, CitationQuote } from '../workflow';
import { useResource } from './api';

type SourceChunk = { content: string; currently_effective: boolean; heading?: string; page?: number; version: string };

function quoteRanges(content: string, quotes: CitationQuote[]) {
  const ranges: { start: number; end: number }[] = [];
  for (const quote of quotes) {
    if (!quote || typeof quote.text !== 'string' || !quote.text) continue;
    if (Number.isInteger(quote.start) && Number.isInteger(quote.end) && quote.start >= 0
        && quote.end <= content.length && quote.end > quote.start && content.slice(quote.start, quote.end) === quote.text) {
      ranges.push({ start: quote.start, end: quote.end });
    } else {
      const index = content.indexOf(quote.text);
      if (index >= 0) ranges.push({ start: index, end: index + quote.text.length });
    }
  }
  return ranges.sort((a, b) => a.start - b.start).reduce<{ start: number; end: number }[]>((merged, range) => {
    const last = merged.at(-1);
    if (last && range.start <= last.end) last.end = Math.max(last.end, range.end);
    else merged.push({ ...range });
    return merged;
  }, []);
}

function HighlightedContent({ content, quotes }: { content: string; quotes: CitationQuote[] }) {
  const ranges = quoteRanges(content, quotes);
  if (!ranges.length) return <>{content}</>;
  const parts: ReactNode[] = [];
  let cursor = 0;
  ranges.forEach((range, index) => {
    if (range.start > cursor) parts.push(content.slice(cursor, range.start));
    parts.push(<mark key={index} className="citation-mark">{content.slice(range.start, range.end)}</mark>);
    cursor = range.end;
  });
  if (cursor < content.length) parts.push(content.slice(cursor));
  return <>{parts}</>;
}

function Preview({ citation }: { citation: Citation }) {
  const source = useResource<SourceChunk>(`/api/knowledge/documents/${encodeURIComponent(citation.document_id)}/chunks/${encodeURIComponent(citation.chunk_id!)}`);
  const quotes = Array.isArray(citation.quotes) ? citation.quotes : [];
  return <div className="citation-preview">
    {source.loading && <p role="status">正在核对引用…</p>}
    {source.error && <p role="alert">{source.error}</p>}
    {source.data && <>
      {!!quotes.length && <div className="citation-quotes" aria-label="引用原文">
        <span className="citation-quotes-label">依据原文</span>
        {quotes.map((quote, index) => <blockquote key={index} className="citation-quote">
          <mark>{quote.text}</mark>
          <small>支持陈述 {quote.claim}</small>
        </blockquote>)}
      </div>}
      <strong>{source.data.page ? `第 ${source.data.page} 页` : source.data.heading || '正文切片'} · {source.data.version}</strong>
      <details className="citation-full" open={quotes.length === 0}>
        <summary>查看所在段落全文</summary>
        <p><HighlightedContent content={source.data.content} quotes={quotes} /></p>
      </details>
      {!source.data.currently_effective && <p role="status">这是历史引用，目前已不属于有效检索资料，请核对最新版本。</p>}
    </>}
  </div>;
}

export default function CitationBlock({ citation, anchorId, open: controlledOpen, onOpenChange }: {
  citation: Citation;
  anchorId?: string;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const [localOpen, setLocalOpen] = useState(false);
  const open = controlledOpen ?? localOpen;
  if (!citation.chunk_id || !/^[a-zA-Z0-9_-]+$/.test(citation.document_id) || !/^[a-zA-Z0-9_-]+$/.test(citation.chunk_id)) return null;
  function setOpen(value: boolean) {
    if (controlledOpen === undefined) setLocalOpen(value);
    onOpenChange?.(value);
  }
  return <div className="citation-block" id={anchorId} tabIndex={-1}>
    <button className="desk-text" aria-expanded={open} onClick={() => setOpen(!open)}>[{citation.number}] {open ? '收起引用正文' : '核对引用正文'}</button>
    {open && <Preview citation={citation} />}
  </div>;
}
