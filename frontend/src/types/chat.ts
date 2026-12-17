export type Role = 'user' | 'assistant' | 'tool';

export interface ChatMessage {
  id: string;
  role: Role;
  content: string;
}

export interface Conversation {
  id: string;
  title: string;
  /** Server's `updated_at`: changes whenever messages change. Used to validate the cache. */
  updatedAt: string;
}

/** Server-Sent Event payloads from POST /api/chat/stream */
export type StreamEvent =
  | { type: 'token'; content: string }
  | { type: 'tool_start'; name: string }
  | { type: 'tool_end'; name: string }
  | { type: 'done'; conversationId: string; updatedAt: string }
  | { type: 'error'; message: string };
