import { useMemo, useState, type ReactNode } from 'react';
import type { Conversation } from '../types/chat';
import { PencilIcon, PlusIcon, SearchIcon, SidebarIcon, TrashIcon } from './icons';

interface Props {
  conversations: Conversation[];
  activeId: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onDelete: (id: string) => void;
  onRename: (id: string, title: string) => void;
  onClose: () => void;
  /** Shown next to the close button (the Chat | Blogs switch). */
  header?: ReactNode;
}

const DAY = 86_400_000;

function groupLabel(iso: string): string {
  const start = new Date().setHours(0, 0, 0, 0);
  const t = new Date(iso).getTime();
  if (t >= start) return 'Today';
  if (t >= start - DAY) return 'Yesterday';
  if (t >= start - 7 * DAY) return 'Previous 7 days';
  return 'Older';
}

function Row({
  conv,
  active,
  onSelect,
  onDelete,
  onRename,
}: {
  conv: Conversation;
  active: boolean;
  onSelect: () => void;
  onDelete: () => void;
  onRename: (title: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(conv.title);

  const finish = (save: boolean) => {
    setEditing(false);
    if (save) onRename(draft);
  };

  if (editing) {
    return (
      <input
        autoFocus
        value={draft}
        aria-label="Rename conversation"
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => finish(true)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') finish(true);
          if (e.key === 'Escape') finish(false);
        }}
        className="bg-elevated w-full rounded-lg px-3 py-2 text-sm ring-1 ring-white/20 outline-none"
      />
    );
  }

  return (
    <div
      className={`group flex items-center rounded-lg transition ${active ? 'bg-elevated' : 'hover:bg-hover'}`}
    >
      <button
        type="button"
        onClick={onSelect}
        aria-current={active ? 'page' : undefined}
        className="min-w-0 flex-1 truncate px-3 py-2 text-left text-sm"
      >
        {conv.title}
      </button>
      <div className="flex gap-1 pr-2 opacity-0 transition group-focus-within:opacity-100 group-hover:opacity-100">
        <button
          type="button"
          aria-label="Rename"
          onClick={() => {
            setDraft(conv.title);
            setEditing(true);
          }}
          className="text-muted hover:text-fg"
        >
          <PencilIcon width={15} height={15} />
        </button>
        <button
          type="button"
          aria-label="Delete"
          onClick={() => window.confirm('Delete this chat?') && onDelete()}
          className="text-muted hover:text-red-400"
        >
          <TrashIcon width={15} height={15} />
        </button>
      </div>
    </div>
  );
}

export default function Sidebar({
  conversations,
  activeId,
  onSelect,
  onNew,
  onDelete,
  onRename,
  onClose,
  header,
}: Props) {
  const [query, setQuery] = useState('');

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const map = new Map<string, Conversation[]>();
    for (const c of conversations) {
      if (q && !c.title.toLowerCase().includes(q)) continue;
      const label = groupLabel(c.updatedAt);
      map.set(label, [...(map.get(label) ?? []), c]);
    }
    return [...map.entries()];
  }, [conversations, query]);

  return (
    <div className="bg-sidebar flex h-full w-72 flex-col p-2">
      <div className="flex items-center gap-2 px-1 pb-2">
        <button
          type="button"
          onClick={onClose}
          aria-label="Close sidebar"
          className="text-muted hover:bg-hover hover:text-fg rounded-lg p-2 transition"
        >
          <SidebarIcon />
        </button>
        {header && <div className="flex-1">{header}</div>}
      </div>
      <button
        type="button"
        onClick={onNew}
        className="hover:bg-hover flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition"
      >
        <PlusIcon /> New chat
      </button>
      <div className="relative my-2">
        <SearchIcon
          className="text-muted pointer-events-none absolute top-1/2 left-3 -translate-y-1/2"
          width={15}
          height={15}
        />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search chats"
          aria-label="Search chats"
          className="ring-line placeholder:text-muted w-full rounded-lg bg-transparent py-2 pr-3 pl-9 text-sm ring-1 outline-none focus:ring-white/25"
        />
      </div>
      <nav className="flex-1 overflow-y-auto pt-2" aria-label="Conversations">
        {groups.length === 0 && (
          <p className="text-muted px-3 py-4 text-sm">
            {query ? 'No matching chats' : 'No conversations yet'}
          </p>
        )}
        {groups.map(([label, items]) => (
          <section key={label} className="mb-4">
            <h2 className="text-muted px-3 pb-1 text-xs font-medium">{label}</h2>
            {items.map((c) => (
              <Row
                key={c.id}
                conv={c}
                active={c.id === activeId}
                onSelect={() => onSelect(c.id)}
                onDelete={() => onDelete(c.id)}
                onRename={(t) => onRename(c.id, t)}
              />
            ))}
          </section>
        ))}
      </nav>
    </div>
  );
}
