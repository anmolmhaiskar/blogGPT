import { useCallback, useEffect, useRef, useState } from 'react';
import {
  deleteConversation,
  getMessages,
  listConversations,
  renameConversation,
  streamChat,
} from '../api/client';
import type { ChatMessage, Conversation } from '../types/chat';

/**
 * The server is the source of truth; localStorage is a cache.
 *
 * - On load we fetch the conversation list (small: no messages) and compare each
 *   conversation's server `updatedAt` with `cachedAt[id]`, the `updatedAt` our cached
 *   messages belong to. Same → use the cache. Different/missing → drop it and refetch
 *   the messages lazily when that chat is opened.
 * - A finished stream's `done` event carries the new `updatedAt`, so a chat we just
 *   talked in stays cached without another request.
 */
const KEY = 'convogpt:v1';

interface Store {
  conversations: Conversation[];
  messages: Record<string, ChatMessage[]>;
  cachedAt: Record<string, string>;
}

function load(): Store {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<Store>;
      return {
        conversations: parsed.conversations ?? [],
        messages: parsed.messages ?? {},
        cachedAt: parsed.cachedAt ?? {},
      };
    }
  } catch {
    // corrupted storage: start fresh
  }
  return { conversations: [], messages: {}, cachedAt: {} };
}

function save(store: Store) {
  try {
    localStorage.setItem(KEY, JSON.stringify(store));
  } catch {
    // quota exceeded: ignore
  }
}

/** Replace the local list with the server's; keep only cached messages that are still current. */
function reconcile(local: Store, server: Conversation[], keepId: string | null): Store {
  const conversations = [...server];
  const inFlight = keepId && local.conversations.find((c) => c.id === keepId);
  if (inFlight && !server.some((c) => c.id === keepId)) conversations.unshift(inFlight);

  const messages: Store['messages'] = {};
  const cachedAt: Store['cachedAt'] = {};
  for (const conv of conversations) {
    const msgs = local.messages[conv.id];
    const version = local.cachedAt[conv.id];
    if (msgs && (version === conv.updatedAt || conv.id === keepId)) {
      messages[conv.id] = msgs;
      if (version) cachedAt[conv.id] = version;
    }
  }
  return { conversations, messages, cachedAt };
}

const uid = () => crypto.randomUUID();

export function useChat() {
  const [store, setStore] = useState<Store>(load);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [tool, setTool] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const streamingIdRef = useRef<string | null>(null);

  // Persist only when not mid-stream (avoids writing on every token).
  const commit = useCallback((updater: (s: Store) => Store, persist: boolean) => {
    setStore((s) => {
      const next = updater(s);
      if (persist) save(next);
      return next;
    });
  }, []);

  /** Pull the conversation list from the server. If the server is unreachable, keep the cache. */
  const sync = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const server = await listConversations(signal);
        commit((s) => reconcile(s, server, streamingIdRef.current), true);
      } catch {
        // offline / backend down: the cached copy is still usable
      }
    },
    [commit],
  );

  useEffect(() => {
    const ctrl = new AbortController();
    void sync(ctrl.signal);
    return () => ctrl.abort();
  }, [sync]);

  // Lazily load messages for the open chat when the cache is missing or stale.
  const activeConv = store.conversations.find((c) => c.id === activeId);
  const activeVersion = activeConv?.updatedAt;
  const activeCachedAt = activeId ? store.cachedAt[activeId] : undefined;
  useEffect(() => {
    if (!activeId || !activeVersion || streaming || activeCachedAt === activeVersion) return;
    const ctrl = new AbortController();
    getMessages(activeId, ctrl.signal)
      .then((msgs) =>
        commit(
          (s) => ({
            ...s,
            messages: { ...s.messages, [activeId]: msgs },
            cachedAt: { ...s.cachedAt, [activeId]: activeVersion },
          }),
          true,
        ),
      )
      .catch(() => {
        // aborted or offline: keep whatever we have
      });
    return () => ctrl.abort();
  }, [activeId, activeVersion, activeCachedAt, streaming, commit]);

  const stop = useCallback(() => abortRef.current?.abort(), []);

  const run = useCallback(
    async (
      id: string,
      text: string,
      history: ChatMessage[],
      opts: { title?: string; regenerate?: boolean } = {},
    ) => {
      const userMsg: ChatMessage = { id: uid(), role: 'user', content: text };
      const reply: ChatMessage = { id: uid(), role: 'assistant', content: '' };
      const now = new Date().toISOString();

      commit((s) => {
        const existing = s.conversations.find((c) => c.id === id);
        const conv: Conversation = {
          id,
          title: existing?.title ?? opts.title ?? 'New chat',
          updatedAt: existing?.updatedAt ?? now,
        };
        return {
          ...s,
          conversations: [conv, ...s.conversations.filter((c) => c.id !== id)],
          messages: { ...s.messages, [id]: [...history, userMsg, reply] },
        };
      }, false);
      setActiveId(id);
      setStreaming(true);
      setTool(null);
      streamingIdRef.current = id;

      const ctrl = new AbortController();
      abortRef.current = ctrl;
      let finishedAt: string | null = null;
      const patch = (fn: (c: string) => string) =>
        commit(
          (s) =>
            s.messages[id]
              ? {
                  ...s,
                  messages: {
                    ...s.messages,
                    [id]: s.messages[id].map((m) =>
                      m.id === reply.id ? { ...m, content: fn(m.content) } : m,
                    ),
                  },
                }
              : s,
          false,
        );

      try {
        await streamChat({
          conversationId: id,
          message: text,
          regenerate: opts.regenerate,
          signal: ctrl.signal,
          onEvent: (e) => {
            if (e.type === 'token') patch((c) => c + e.content);
            else if (e.type === 'tool_start') setTool(e.name);
            else if (e.type === 'tool_end') setTool(null);
            else if (e.type === 'error') patch((c) => `${c}\n\n**Error:** ${e.message}`);
            else if (e.type === 'done') finishedAt = e.updatedAt;
          },
        });
      } catch (err) {
        if (!ctrl.signal.aborted) {
          patch(
            (c) => `${c}\n\n**Error:** ${err instanceof Error ? err.message : 'Request failed'}`,
          );
        }
      } finally {
        abortRef.current = null;
        streamingIdRef.current = null;
        setStreaming(false);
        setTool(null);
        // Mark what we have on screen as the cached version:
        // - done: it matches the server's new updatedAt exactly.
        // - stopped/failed: keep it for now (no flicker); the next sync sees the server's
        //   newer updatedAt and refetches the saved version.
        commit((s) => {
          const version = finishedAt ?? s.conversations.find((c) => c.id === id)?.updatedAt ?? now;
          return {
            ...s,
            conversations: s.conversations.map((c) =>
              c.id === id ? { ...c, updatedAt: version } : c,
            ),
            cachedAt: { ...s.cachedAt, [id]: version },
          };
        }, true);
      }
    },
    [commit],
  );

  const send = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || streaming) return;
      const history = activeId ? (store.messages[activeId] ?? []) : [];
      const title = trimmed.length > 40 ? `${trimmed.slice(0, 40)}…` : trimmed;
      void run(activeId ?? uid(), trimmed, history, { title });
    },
    [activeId, store.messages, streaming, run],
  );

  const regenerate = useCallback(() => {
    if (!activeId || streaming) return;
    const msgs = store.messages[activeId] ?? [];
    let idx = msgs.length - 1;
    while (idx >= 0 && msgs[idx]?.role !== 'user') idx--;
    const last = msgs[idx];
    if (!last) return;
    void run(activeId, last.content, msgs.slice(0, idx), { regenerate: true });
  }, [activeId, store.messages, streaming, run]);

  const newChat = useCallback(() => {
    stop();
    setActiveId(null);
  }, [stop]);

  const select = useCallback(
    (id: string) => {
      if (id === activeId) return;
      stop();
      setActiveId(id);
    },
    [activeId, stop],
  );

  const remove = useCallback(
    (id: string) => {
      if (id === activeId) {
        stop();
        setActiveId(null);
      }
      commit((s) => {
        const { [id]: _removed, ...messages } = s.messages;
        const { [id]: _version, ...cachedAt } = s.cachedAt;
        void _removed;
        void _version;
        return { conversations: s.conversations.filter((c) => c.id !== id), messages, cachedAt };
      }, true);
      // Optimistic: already gone locally. If the server call fails, re-sync restores the truth.
      deleteConversation(id).catch(() => void sync());
    },
    [activeId, stop, commit, sync],
  );

  const rename = useCallback(
    (id: string, title: string) => {
      const t = title.trim();
      if (!t) return;
      commit(
        (s) => ({
          ...s,
          conversations: s.conversations.map((c) => (c.id === id ? { ...c, title: t } : c)),
        }),
        true,
      );
      renameConversation(id, t).catch(() => void sync());
    },
    [commit, sync],
  );

  return {
    conversations: store.conversations,
    messages: activeId ? (store.messages[activeId] ?? []) : [],
    activeId,
    streaming,
    tool,
    send,
    stop,
    regenerate,
    newChat,
    select,
    remove,
    rename,
  };
}
