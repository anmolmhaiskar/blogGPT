import type { Blog, BlogOptions, BlogSummary, Outline, ReviewAction } from '../types/blog';
import { API_BASE, request } from './client';

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const listBlogs = (signal?: AbortSignal) => request<BlogSummary[]>('/api/blogs', { signal });

export const getBlog = (id: string, signal?: AbortSignal) =>
  request<Blog>(`/api/blogs/${id}`, { signal });

export const createBlog = (topic: string, options: Partial<BlogOptions>) =>
  request<Blog>('/api/blogs', json('POST', { topic, options }));

export const saveOutline = (id: string, outline: Outline) =>
  request<Blog>(`/api/blogs/${id}/outline`, json('PUT', outline));

export const approveOutline = (id: string) =>
  request<Blog>(`/api/blogs/${id}/approve`, json('POST'));

export const reviewBlog = (id: string, action: ReviewAction, instructions = '') =>
  request<Blog>(`/api/blogs/${id}/review`, json('POST', { action, instructions }));

export const retryBlog = (id: string) => request<Blog>(`/api/blogs/${id}/retry`, json('POST'));

export const deleteBlog = (id: string) => request<void>(`/api/blogs/${id}`, { method: 'DELETE' });

/** Image links in the Markdown are relative to the backend ("/media/blogs/..."). */
export const mediaUrl = (src: string | undefined): string | undefined =>
  src?.startsWith('/media/') ? `${API_BASE}${src}` : src;
