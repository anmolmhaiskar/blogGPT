import { isValidElement, type ReactNode } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { ChatMessage } from '../types/chat';
import CopyButton from './CopyButton';
import { RefreshIcon, SparkIcon, WrenchIcon } from './icons';

function CodeBlock({ children }: { children?: ReactNode }) {
  let lang = 'code';
  let text = '';
  if (isValidElement<{ className?: string; children?: ReactNode }>(children)) {
    lang = /language-(\w+)/.exec(children.props.className ?? '')?.[1] ?? 'code';
    text = String(children.props.children ?? '').replace(/\n$/, '');
  }
  return (
    <div className="not-prose border-line my-4 overflow-hidden rounded-xl border bg-[#0d0d0d]">
      <div className="bg-elevated flex items-center justify-between px-4 py-2">
        <span className="text-muted text-xs">{lang}</span>
        <CopyButton text={text} label="Copy code" />
      </div>
      <pre className="overflow-x-auto p-4 text-[13px] leading-6">
        <code className="font-mono">{text}</code>
      </pre>
    </div>
  );
}

interface Props {
  message: ChatMessage;
  isLast: boolean;
  streaming: boolean;
  tool: string | null;
  onRegenerate: () => void;
}

export default function MessageBubble({ message, isLast, streaming, tool, onRegenerate }: Props) {
  if (message.role === 'user') {
    return (
      <div className="animate-rise flex justify-end">
        <div className="bg-elevated max-w-[85%] rounded-3xl px-5 py-2.5 break-words whitespace-pre-wrap">
          {message.content}
        </div>
      </div>
    );
  }

  const active = isLast && streaming;
  const waiting = active && !message.content;

  return (
    <div className="group animate-rise flex gap-4">
      <div className="border-line text-fg mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full border">
        <SparkIcon width={16} height={16} />
      </div>
      <div className="min-w-0 flex-1">
        {tool && active && (
          <div className="border-line bg-hover text-muted mb-2 inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs">
            <WrenchIcon width={13} height={13} className="animate-pulse" />
            Using {tool}…
          </div>
        )}
        {waiting && !tool ? (
          <div className="flex h-8 items-center gap-1" aria-label="Thinking">
            {[0, 150, 300].map((d) => (
              <span
                key={d}
                style={{ animationDelay: `${d}ms` }}
                className="bg-muted size-2 animate-bounce rounded-full"
              />
            ))}
          </div>
        ) : (
          <div className="prose prose-invert prose-p:leading-7 prose-a:text-blue-400 prose-table:text-sm prose-th:border prose-th:border-line prose-th:px-3 prose-th:py-2 prose-td:border prose-td:border-line prose-td:px-3 prose-td:py-2 prose-blockquote:border-line prose-blockquote:text-muted prose-code:rounded prose-code:bg-elevated prose-code:px-1.5 prose-code:py-0.5 prose-code:before:content-none prose-code:after:content-none max-w-none break-words">
            <ReactMarkdown remarkPlugins={[remarkGfm]} components={{ pre: CodeBlock }}>
              {message.content}
            </ReactMarkdown>
            {active && (
              <span className="animate-blink bg-fg ml-0.5 inline-block h-4 w-2 translate-y-0.5" />
            )}
          </div>
        )}
        {!active && message.content && (
          <div className="mt-2 flex items-center gap-3 opacity-0 transition group-hover:opacity-100 focus-within:opacity-100">
            <CopyButton text={message.content} />
            {isLast && (
              <button
                type="button"
                onClick={onRegenerate}
                aria-label="Regenerate"
                className="text-muted hover:text-fg transition"
              >
                <RefreshIcon width={15} height={15} />
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
