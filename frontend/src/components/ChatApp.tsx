import { useState } from 'react';
import ChatWindow from './ChatWindow';
import { PlusIcon, SidebarIcon } from './icons';
import ModeSwitch, { type Mode } from './ModeSwitch';
import Sidebar from './Sidebar';
import { useChat } from '../hooks/useChat';

/** The chat screen (unchanged; was App.tsx before the blog writer was added). */
export default function ChatApp({ onMode }: { onMode: (mode: Mode) => void }) {
  const chat = useChat();
  const [open, setOpen] = useState(() => window.innerWidth >= 768);

  // On mobile, picking a chat should reveal the conversation.
  const closeOnMobile = () => {
    if (window.innerWidth < 768) setOpen(false);
  };

  const activeTitle = chat.conversations.find((c) => c.id === chat.activeId)?.title;

  return (
    <div className="bg-surface text-fg flex h-full overflow-hidden">
      {open && (
        <div
          className="fixed inset-0 z-30 bg-black/60 md:hidden"
          onClick={() => setOpen(false)}
          aria-hidden
        />
      )}
      <aside
        className={`fixed inset-y-0 left-0 z-40 shrink-0 overflow-hidden transition-all duration-200 md:static ${
          open ? 'w-72 translate-x-0' : 'w-72 -translate-x-full md:w-0 md:translate-x-0'
        }`}
      >
        <Sidebar
          conversations={chat.conversations}
          activeId={chat.activeId}
          onSelect={(id) => {
            chat.select(id);
            closeOnMobile();
          }}
          onNew={() => {
            chat.newChat();
            closeOnMobile();
          }}
          onDelete={chat.remove}
          onRename={chat.rename}
          onClose={() => setOpen(false)}
          header={<ModeSwitch mode="chat" onChange={onMode} />}
        />
      </aside>

      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-1 px-3">
          {!open && (
            <>
              <button
                type="button"
                onClick={() => setOpen(true)}
                aria-label="Open sidebar"
                className="text-muted hover:bg-hover hover:text-fg rounded-lg p-2 transition"
              >
                <SidebarIcon />
              </button>
              <button
                type="button"
                onClick={chat.newChat}
                aria-label="New chat"
                className="text-muted hover:bg-hover hover:text-fg rounded-lg p-2 transition"
              >
                <PlusIcon />
              </button>
            </>
          )}
          <span className="text-muted ml-2 truncate text-lg font-semibold">
            {activeTitle ?? 'ConvoGPT'}
          </span>
        </header>
        <ChatWindow
          messages={chat.messages}
          streaming={chat.streaming}
          tool={chat.tool}
          onSend={chat.send}
          onStop={chat.stop}
          onRegenerate={chat.regenerate}
        />
      </main>
    </div>
  );
}
