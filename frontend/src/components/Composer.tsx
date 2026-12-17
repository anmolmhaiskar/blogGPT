import { useRef, useState, type KeyboardEvent } from 'react';
import { ArrowUpIcon, StopIcon } from './icons';

interface Props {
  streaming: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
}

export default function Composer({ streaming, onSend, onStop }: Props) {
  const [value, setValue] = useState('');
  const ref = useRef<HTMLTextAreaElement>(null);

  const resize = () => {
    const el = ref.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  };

  const submit = () => {
    if (!value.trim() || streaming) return;
    onSend(value);
    setValue('');
    if (ref.current) ref.current.style.height = 'auto';
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const canSend = value.trim().length > 0;

  return (
    <div className="mx-auto w-full max-w-3xl px-4 pb-4">
      <div className="bg-elevated flex items-end gap-2 rounded-3xl py-2 pr-2 pl-5 ring-1 ring-transparent transition focus-within:ring-white/15">
        <textarea
          ref={ref}
          rows={1}
          autoFocus
          value={value}
          placeholder="Message ConvoGPT"
          aria-label="Message"
          onChange={(e) => {
            setValue(e.target.value);
            resize();
          }}
          onKeyDown={onKeyDown}
          className="placeholder:text-muted max-h-[200px] flex-1 resize-none bg-transparent py-2 leading-6 outline-none"
        />
        {streaming ? (
          <button
            type="button"
            onClick={onStop}
            aria-label="Stop generating"
            className="bg-fg flex size-9 shrink-0 items-center justify-center rounded-full text-black transition hover:bg-white"
          >
            <StopIcon width={16} height={16} />
          </button>
        ) : (
          <button
            type="button"
            onClick={submit}
            disabled={!canSend}
            aria-label="Send message"
            className="bg-fg flex size-9 shrink-0 items-center justify-center rounded-full text-black transition hover:bg-white disabled:cursor-not-allowed disabled:bg-white/20 disabled:text-white/40"
          >
            <ArrowUpIcon width={18} height={18} />
          </button>
        )}
      </div>
      <p className="text-muted mt-2 text-center text-xs">
        ConvoGPT can make mistakes. Check important info.
      </p>
    </div>
  );
}
