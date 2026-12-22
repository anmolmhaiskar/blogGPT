import { useCallback, useEffect, useState } from 'react';
import {
  approveOutline,
  createBlog,
  deleteBlog,
  getBlog,
  listBlogs,
  retryBlog,
  reviewBlog,
  saveOutline,
} from '../api/blogs';
import type { Blog, BlogOptions, BlogSummary, Outline, ReviewAction } from '../types/blog';
import { BUSY_STATUSES } from '../types/blog';

/** How often to ask "how far along is it?" while research or writing runs. */
const POLL_MS = 2000;

const message = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong.');

const toSummary = (b: Blog): BlogSummary => ({
  id: b.id,
  topic: b.topic,
  title: b.title,
  status: b.status,
  updated_at: b.updated_at,
});

/**
 * Blogs list + the open blog. The slow work runs on the server; while a blog is
 * `researching` or `writing` we poll GET /api/blogs/{id} every 2 s for its status and stage.
 */
export function useBlogs() {
  const [blogs, setBlogs] = useState<BlogSummary[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null); // null = "New blog" form
  const [blog, setBlog] = useState<Blog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false); // an action request is in flight

  // Keep the list in step with whatever we just learned about one blog.
  const remember = useCallback((b: Blog) => {
    setBlog(b);
    setBlogs((list) => [toSummary(b), ...list.filter((s) => s.id !== b.id)]);
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    listBlogs(ctrl.signal)
      .then(setBlogs)
      .catch((e: unknown) => {
        if (!ctrl.signal.aborted) setError(message(e));
      });
    return () => ctrl.abort();
  }, []);

  const current = blog && blog.id === activeId ? blog : null;
  const working = current !== null && BUSY_STATUSES.includes(current.status);

  // Load the open blog; keep polling while it is busy. Re-runs when it starts/stops working.
  useEffect(() => {
    if (!activeId) return;
    const ctrl = new AbortController();
    let timer: number | undefined;
    const load = async () => {
      try {
        const b = await getBlog(activeId, ctrl.signal);
        setBlog(b);
        setBlogs((list) => list.map((s) => (s.id === b.id ? toSummary(b) : s)));
        if (BUSY_STATUSES.includes(b.status)) timer = window.setTimeout(load, POLL_MS);
      } catch (e) {
        if (!ctrl.signal.aborted) setError(message(e));
      }
    };
    void load();
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [activeId, working]);

  /** Run an action; show its error instead of throwing. Returns whether it worked. */
  const run = useCallback(
    async (action: () => Promise<Blog | void>): Promise<boolean> => {
      setPending(true);
      setError(null);
      try {
        const result = await action();
        if (result) remember(result);
        return true;
      } catch (e) {
        setError(message(e));
        return false;
      } finally {
        setPending(false);
      }
    },
    [remember],
  );

  const select = useCallback((id: string | null) => {
    setError(null);
    setActiveId(id);
  }, []);

  return {
    blogs,
    activeId,
    blog: current,
    error,
    pending,
    clearError: () => setError(null),
    select,
    newBlog: () => select(null),
    create: (topic: string, options: Partial<BlogOptions>) =>
      run(async () => {
        const b = await createBlog(topic, options);
        setActiveId(b.id);
        return b;
      }),
    approveOutline: (id: string, outline: Outline) =>
      run(async () => {
        await saveOutline(id, outline);
        return approveOutline(id);
      }),
    review: (id: string, action: ReviewAction, instructions = '') =>
      run(() => reviewBlog(id, action, instructions)),
    retry: (id: string) => run(() => retryBlog(id)),
    remove: (id: string) =>
      run(async () => {
        await deleteBlog(id);
        setBlogs((list) => list.filter((s) => s.id !== id));
        if (id === activeId) setActiveId(null);
      }),
  };
}

export type BlogsState = ReturnType<typeof useBlogs>;
