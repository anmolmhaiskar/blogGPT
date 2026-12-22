import { useState } from 'react';
import { useBlogs } from '../../hooks/useBlogs';
import type { BlogStatus, BlogSummary } from '../../types/blog';
import { PlusIcon, SidebarIcon, TrashIcon } from '../icons';
import ModeSwitch, { type Mode } from '../ModeSwitch';
import BlogView from './BlogView';
import NewBlogForm from './NewBlogForm';

const STATUS: Record<BlogStatus, { label: string; className: string }> = {
  researching: { label: 'Researching', className: 'text-sky-300' },
  awaiting_approval: { label: 'Outline ready', className: 'text-amber-300' },
  writing: { label: 'Writing', className: 'text-sky-300' },
  awaiting_review: { label: 'Ready to review', className: 'text-amber-300' },
  evaluating: { label: 'Checking', className: 'text-sky-300' },
  done: { label: 'Approved', className: 'text-emerald-300' },
  failed: { label: 'Failed', className: 'text-red-300' },
};

function Row({
  blog,
  active,
  onSelect,
  onDelete,
}: {
  blog: BlogSummary;
  active: boolean;
  onSelect: () => void;
  onDelete: () => void;
}) {
  const status = STATUS[blog.status];
  return (
    <div
      className={`group flex items-center rounded-lg transition ${active ? 'bg-elevated' : 'hover:bg-hover'}`}
    >
      <button
        type="button"
        onClick={onSelect}
        aria-current={active ? 'page' : undefined}
        className="min-w-0 flex-1 px-3 py-2 text-left"
      >
        <span className="block truncate text-sm">{blog.title}</span>
        <span className={`text-xs ${status.className}`}>{status.label}</span>
      </button>
      <button
        type="button"
        aria-label="Delete blog"
        onClick={() => window.confirm('Delete this blog and its images?') && onDelete()}
        className="text-muted pr-3 opacity-0 transition group-focus-within:opacity-100 group-hover:opacity-100 hover:text-red-400"
      >
        <TrashIcon width={15} height={15} />
      </button>
    </div>
  );
}

export default function BlogsApp({ onMode }: { onMode: (mode: Mode) => void }) {
  const state = useBlogs();
  const [open, setOpen] = useState(() => window.innerWidth >= 768);
  const closeOnMobile = () => {
    if (window.innerWidth < 768) setOpen(false);
  };
  const { blog } = state;
  const loading = state.activeId !== null && blog === null;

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
        <div className="bg-sidebar flex h-full w-72 flex-col gap-2 p-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="Close sidebar"
              className="text-muted hover:bg-hover hover:text-fg rounded-lg p-2 transition"
            >
              <SidebarIcon />
            </button>
            <div className="flex-1">
              <ModeSwitch mode="blogs" onChange={onMode} />
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              state.newBlog();
              closeOnMobile();
            }}
            className="hover:bg-hover flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition"
          >
            <PlusIcon /> New blog
          </button>
          <nav className="flex-1 overflow-y-auto pt-2" aria-label="Blogs">
            {state.blogs.length === 0 && (
              <p className="text-muted px-3 py-4 text-sm">No blogs yet</p>
            )}
            {state.blogs.map((b) => (
              <Row
                key={b.id}
                blog={b}
                active={b.id === state.activeId}
                onSelect={() => {
                  state.select(b.id);
                  closeOnMobile();
                }}
                onDelete={() => void state.remove(b.id)}
              />
            ))}
          </nav>
        </div>
      </aside>

      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-1 px-3">
          {!open && (
            <button
              type="button"
              onClick={() => setOpen(true)}
              aria-label="Open sidebar"
              className="text-muted hover:bg-hover hover:text-fg rounded-lg p-2 transition"
            >
              <SidebarIcon />
            </button>
          )}
          <span className="text-muted ml-2 truncate text-lg font-semibold">
            {blog?.title ?? 'Blog writer'}
          </span>
        </header>

        {state.error && (
          <div
            role="alert"
            className="mx-auto mb-2 flex w-full max-w-3xl items-start justify-between gap-3 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-200"
          >
            <span>{state.error}</span>
            <button
              type="button"
              onClick={state.clearError}
              aria-label="Dismiss"
              className="opacity-70 hover:opacity-100"
            >
              ×
            </button>
          </div>
        )}

        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
          {state.activeId === null && (
            <NewBlogForm pending={state.pending} onCreate={(t, o) => void state.create(t, o)} />
          )}
          {loading && <p className="text-muted m-auto text-sm">Loading…</p>}
          {blog && (
            <BlogView
              blog={blog}
              pending={state.pending}
              onApproveOutline={(outline) => void state.approveOutline(blog.id, outline)}
              onReview={(action, instructions) => state.review(blog.id, action, instructions)}
              onRetry={() => void state.retry(blog.id)}
            />
          )}
        </div>
      </main>
    </div>
  );
}
