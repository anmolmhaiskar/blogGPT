import { useState } from 'react';
import type { Blog, Outline, ReviewAction } from '../../types/blog';
import CopyButton from '../CopyButton';
import { DownloadIcon, RefreshIcon } from '../icons';
import BlogArticle from './BlogArticle';
import OutlineEditor from './OutlineEditor';

const STAGES: Record<string, string> = {
  planning: 'Planning the research',
  searching: 'Searching the web',
  outlining: 'Drafting the outline',
  writing_sections: 'Writing sections',
  writing_intro_conclusion: 'Writing the intro and conclusion',
  generating_images: 'Creating illustrations',
  planning_edits: 'Working out your changes',
  revising: 'Applying your changes',
};

/** "writing_sections:2/5" → label + progress. */
function describeStage(blog: Blog): { label: string; done?: number; total?: number } {
  const [name = '', count] = (blog.stage ?? '').split(':');
  const [done, total] = (count ?? '').split('/').map(Number);
  const fallback = blog.status === 'researching' ? 'Researching' : 'Writing';
  return { label: STAGES[name] ?? fallback, done, total };
}

function Progress({ blog }: { blog: Blog }) {
  const { label, done, total } = describeStage(blog);
  const hasCount = total !== undefined && done !== undefined && total > 0;
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-4 pb-16 text-center">
      <div className="border-line size-10 animate-spin rounded-full border-2 border-t-white" />
      <div>
        <p className="text-lg font-medium" aria-live="polite">
          {label}
          {hasCount && ` (${done}/${total})`}…
        </p>
        <p className="text-muted mt-1 text-sm">
          {blog.status === 'researching'
            ? 'Usually under a minute. You can leave this page; it keeps going.'
            : 'Usually 1–3 minutes. You can leave this page; it keeps going.'}
        </p>
      </div>
      {hasCount && (
        <div className="bg-elevated h-1.5 w-64 overflow-hidden rounded-full">
          <div
            className="h-full bg-white/70 transition-all"
            style={{ width: `${Math.round((100 * done) / total)}%` }}
          />
        </div>
      )}
    </div>
  );
}

function download(blog: Blog) {
  const slug = blog.title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '');
  const url = URL.createObjectURL(new Blob([blog.content_md], { type: 'text/markdown' }));
  const a = Object.assign(document.createElement('a'), { href: url, download: `${slug}.md` });
  a.click();
  URL.revokeObjectURL(url);
}

function ReviewPanel({
  blog,
  pending,
  onReview,
}: {
  blog: Blog;
  pending: boolean;
  onReview: (action: ReviewAction, instructions?: string) => Promise<boolean>;
}) {
  const [text, setText] = useState('');
  const canChange = blog.edits_left > 0 && text.trim().length > 0 && !pending;
  const send = async (action: ReviewAction) => {
    if (await onReview(action, action === 'approve' ? '' : text.trim())) setText('');
  };

  return (
    <div className="border-line bg-surface/95 sticky bottom-0 border-t px-4 py-4 backdrop-blur">
      <div className="mx-auto max-w-3xl space-y-3">
        <div className="flex items-baseline justify-between gap-2">
          <p className="text-sm font-medium">Step 2 · Review the whole post</p>
          <p className="text-muted text-xs">
            {blog.edits_left > 0
              ? `${blog.edits_left} change${blog.edits_left === 1 ? '' : 's'} left`
              : 'No changes left: approve or delete'}
          </p>
        </div>
        <textarea
          rows={2}
          maxLength={2000}
          value={text}
          disabled={blog.edits_left === 0}
          onChange={(e) => setText(e.target.value)}
          placeholder="All your changes at once, e.g. “Make section 2 shorter and add a real example; punchier title”"
          className="bg-elevated ring-line placeholder:text-muted w-full resize-none rounded-lg px-3 py-2 text-sm ring-1 outline-none focus:ring-white/25 disabled:opacity-40"
        />
        <div className="flex flex-wrap justify-end gap-2">
          <button
            type="button"
            disabled={!canChange}
            onClick={() => void send('reject')}
            title="Rewrite the whole post, taking your note into account"
            className="border-line hover:bg-hover rounded-lg border px-4 py-2 text-sm transition disabled:opacity-40"
          >
            Reject & rewrite
          </button>
          <button
            type="button"
            disabled={!canChange}
            onClick={() => void send('edit')}
            title="Change only the parts your note is about"
            className="border-line hover:bg-hover rounded-lg border px-4 py-2 text-sm transition disabled:opacity-40"
          >
            Apply changes
          </button>
          <button
            type="button"
            disabled={pending}
            onClick={() => void send('approve')}
            className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-black transition hover:bg-emerald-400 disabled:opacity-40"
          >
            Approve
          </button>
        </div>
      </div>
    </div>
  );
}

interface Props {
  blog: Blog;
  pending: boolean;
  onApproveOutline: (outline: Outline) => void;
  onReview: (action: ReviewAction, instructions?: string) => Promise<boolean>;
  onRetry: () => void;
}

export default function BlogView({ blog, pending, onApproveOutline, onReview, onRetry }: Props) {
  if (blog.status === 'researching' || blog.status === 'writing') return <Progress blog={blog} />;

  if (blog.status === 'awaiting_approval') {
    // key: a fresh editor (fresh local state) for each blog
    return (
      <OutlineEditor key={blog.id} blog={blog} pending={pending} onApprove={onApproveOutline} />
    );
  }

  if (blog.status === 'failed') {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-4 px-4 pb-16 text-center">
        <p className="text-lg font-medium">This blog couldn't be finished</p>
        <p className="text-muted max-w-md text-sm">{blog.error ?? 'Something went wrong.'}</p>
        <button
          type="button"
          disabled={pending}
          onClick={onRetry}
          className="bg-fg text-surface flex items-center gap-2 rounded-xl px-5 py-2.5 text-sm font-semibold disabled:opacity-40"
        >
          <RefreshIcon width={15} height={15} /> Retry
        </button>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto max-w-3xl px-4 py-8">
          {blog.error && (
            <p className="mb-6 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-200">
              {blog.error}
            </p>
          )}
          {blog.status === 'done' && (
            <div className="mb-6 flex items-center gap-4">
              <span className="rounded-full bg-emerald-500/15 px-2.5 py-1 text-xs font-medium text-emerald-300">
                Approved
              </span>
              <CopyButton text={blog.content_md} label="Copy Markdown" />
              <button
                type="button"
                onClick={() => download(blog)}
                className="text-muted hover:text-fg flex items-center gap-1.5 text-xs transition"
              >
                <DownloadIcon width={15} height={15} /> Download .md
              </button>
            </div>
          )}
          <BlogArticle markdown={blog.content_md} />
        </div>
      </div>
      {blog.status === 'awaiting_review' && (
        <ReviewPanel key={blog.id} blog={blog} pending={pending} onReview={onReview} />
      )}
    </div>
  );
}
