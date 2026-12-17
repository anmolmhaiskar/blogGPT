import { useEffect, useRef, useState } from 'react';
import type { ChatMessage } from '../types/chat';
import Composer from './Composer';
import EmptyState from './EmptyState';
import { ArrowDownIcon } from './icons';
import MessageBubble from './MessageBubble';

interface Props {
  messages: ChatMessage[];
  streaming: boolean;
  tool: string | null;
  onSend: (text: string) => void;
  onStop: () => void;
  onRegenerate: () => void;
}

export default function ChatWindow({
  messages,
  streaming,
  tool,
  onSend,
  onStop,
  onRegenerate,
}: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const [showJump, setShowJump] = useState(false);

  const onScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    stick.current = nearBottom;
    setShowJump(!nearBottom);
  };

  // Follow the stream while the user is near the bottom.
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [messages, tool]);

  const jump = () => {
    const el = scrollRef.current;
    if (!el) return;
    stick.current = true;
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
  };

  const send = (text: string) => {
    stick.current = true;
    onSend(text);
  };

  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
      {messages.length === 0 ? (
        <EmptyState onPick={send} />
      ) : (
        <div ref={scrollRef} onScroll={onScroll} className="flex-1 overflow-y-auto">
          <div className="mx-auto flex max-w-3xl flex-col gap-8 px-4 py-6">
            {messages.map((m, i) => (
              <MessageBubble
                key={m.id}
                message={m}
                isLast={i === messages.length - 1}
                streaming={streaming}
                tool={tool}
                onRegenerate={onRegenerate}
              />
            ))}
          </div>
        </div>
      )}
      {showJump && messages.length > 0 && (
        <button
          type="button"
          onClick={jump}
          aria-label="Scroll to latest"
          className="border-line bg-elevated hover:bg-hover absolute bottom-28 left-1/2 flex size-9 -translate-x-1/2 items-center justify-center rounded-full border shadow-lg transition"
        >
          <ArrowDownIcon width={16} height={16} />
        </button>
      )}
      <Composer streaming={streaming} onSend={send} onStop={onStop} />
    </div>
  );
}
