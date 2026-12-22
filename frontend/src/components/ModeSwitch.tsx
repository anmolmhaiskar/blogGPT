import { ChatIcon, DocIcon } from './icons';

export type Mode = 'chat' | 'blogs';

/** Chat | Blogs, at the top of each sidebar. */
export default function ModeSwitch({
  mode,
  onChange,
}: {
  mode: Mode;
  onChange: (mode: Mode) => void;
}) {
  const tab = (value: Mode, label: string, Icon: typeof ChatIcon) => (
    <button
      type="button"
      role="tab"
      aria-selected={mode === value}
      onClick={() => onChange(value)}
      className={`flex flex-1 items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-sm transition ${
        mode === value ? 'bg-elevated text-fg' : 'text-muted hover:text-fg'
      }`}
    >
      <Icon width={15} height={15} /> {label}
    </button>
  );
  return (
    <div role="tablist" aria-label="Mode" className="ring-line flex gap-1 rounded-lg p-1 ring-1">
      {tab('chat', 'Chat', ChatIcon)}
      {tab('blogs', 'Blogs', DocIcon)}
    </div>
  );
}
