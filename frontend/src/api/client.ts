import type { ChatMessage, Conversation, Role, StreamEvent } from '../types/chat';

export const API_BASE = import.meta.env.VITE_API_BASE ?? '';

interface ServerConversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

interface ServerMessage {
  id: string;
  role: Role;
  content: string;
  created_at: string;
}

async function errorMessage(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { error?: { message?: string } };
    if (body.error?.message) return body.error.message;
  } catch {}
  return `Request failed (HTTP ${res.status})`;
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, init);
  if (!res.ok) throw new Error(await errorMessage(res));
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const toConversation = (c: ServerConversation): Conversation => ({
  id: c.id,
  title: c.title,
  updatedAt: c.updated_at,
});

export async function listConversations(signal?: AbortSignal): Promise<Conversation[]> {
  const rows = await request<ServerConversation[]>('/api/conversations', { signal });
  return rows.map(toConversation);
}

export async function getMessages(id: string, signal?: AbortSignal): Promise<ChatMessage[]> {
  const rows = await request<ServerMessage[]>(`/api/conversations/${id}/messages`, { signal });
  return rows.map(({ id: msgId, role, content }) => ({ id: msgId, role, content }));
}

export async function renameConversation(id: string, title: string): Promise<Conversation> {
  const row = await request<ServerConversation>(`/api/conversations/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  });
  return toConversation(row);
}

export async function deleteConversation(id: string): Promise<void> {
  await request<void>(`/api/conversations/${id}`, { method: 'DELETE' });
}

interface StreamArgs {
  conversationId: string;
  message: string;
  regenerate?: boolean;
  signal: AbortSignal;
  onEvent: (event: StreamEvent) => void;
}

export async function streamChat({
  conversationId,
  message,
  regenerate = false,
  signal,
  onEvent,
}: StreamArgs) {
  const res = await fetch(`${API_BASE}/api/chat/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ conversation_id: conversationId, message, regenerate }),
    signal,
  });
  if (!res.ok) throw new Error(await errorMessage(res));
  if (!res.body) throw new Error('Empty response from server');

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
    const frames = buffer.split('\n\n');
    buffer = frames.pop() ?? '';
    for (const frame of frames) {
      const data = frame
        .split('\n')
        .filter((l) => l.startsWith('data:'))
        .map((l) => l.slice(5).trim())
        .join('\n');
      if (!data) continue;
      try {
        onEvent(JSON.parse(data) as StreamEvent);
      } catch {}
    }
  }
}
