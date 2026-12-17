import { useState } from 'react';
import { CheckIcon, CopyIcon } from './icons';

export default function CopyButton({
  text,
  label,
  className = '',
}: {
  text: string;
  label?: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard unavailable
    }
  };

  return (
    <button
      type="button"
      onClick={copy}
      aria-label="Copy"
      className={`text-muted hover:text-fg flex items-center gap-1.5 rounded-md text-xs transition ${className}`}
    >
      {copied ? <CheckIcon width={15} height={15} /> : <CopyIcon width={15} height={15} />}
      {label && <span>{copied ? 'Copied' : label}</span>}
    </button>
  );
}
