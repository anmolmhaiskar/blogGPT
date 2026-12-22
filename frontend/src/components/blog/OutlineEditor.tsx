import { useState } from 'react';
import type { Blog, Depth, Outline, OutlineSection } from '../../types/blog';
import { MAX_SECTIONS } from '../../types/blog';
import { ArrowDownIcon, ArrowUpIcon, ImageIcon, PlusIcon, TrashIcon } from '../icons';

const DEPTHS: { value: Depth; label: string }[] = [
  { value: 'brief', label: 'Brief' },
  { value: 'standard', label: 'Standard' },
  { value: 'deep', label: 'Deep' },
];
const field =
  'bg-elevated ring-line placeholder:text-muted w-full rounded-lg px-3 py-2 text-sm ring-1 outline-none focus:ring-white/25';

const emptySection = (): OutlineSection => ({
  heading: '',
  key_points: [],
  source_ids: [],
  depth: 'standard',
  image_prompt: null,
  diagram_idea: null,
});

interface Props {
  blog: Blog;
  pending: boolean;
  onApprove: (outline: Outline) => void;
}

/** Check and tweak the outline before writing starts: everything here shapes the post. */
export default function OutlineEditor({ blog, pending, onApprove }: Props) {
  // The text area holds key points as lines; split on save.
  const [title, setTitle] = useState(blog.outline?.title ?? blog.title);
  const [sections, setSections] = useState(() =>
    (blog.outline?.sections ?? []).map((s) => ({ ...s, points: s.key_points.join('\n') })),
  );
  const showImages = blog.options.images;
  const imageCount = sections.filter((s) => s.image_prompt?.trim()).length;

  const update = (i: number, patch: Partial<(typeof sections)[number]>) =>
    setSections((list) => list.map((s, n) => (n === i ? { ...s, ...patch } : s)));
  const move = (i: number, by: number) =>
    setSections((list) => {
      const next = [...list];
      const [item] = next.splice(i, 1);
      if (item) next.splice(i + by, 0, item);
      return next;
    });

  const valid = title.trim() && sections.length > 0 && sections.every((s) => s.heading.trim());

  const approve = () => {
    if (!valid) return;
    onApprove({
      title: title.trim(),
      sections: sections.map(({ points, ...s }) => ({
        ...s,
        heading: s.heading.trim(),
        key_points: points
          .split('\n')
          .map((p) => p.replace(/^[-*•]\s*/, '').trim())
          .filter(Boolean),
        image_prompt: showImages ? s.image_prompt?.trim() || null : null,
      })),
    });
  };

  return (
    <div className="mx-auto w-full max-w-3xl space-y-5 px-4 py-8">
      <div>
        <p className="text-muted text-xs font-medium tracking-wide uppercase">Step 1 · Outline</p>
        <h2 className="mt-1 text-xl font-semibold">Check the plan before it's written</h2>
        <p className="text-muted mt-1 text-sm">
          Edit headings and points, reorder, add or remove sections. Depth sets how many words a
          section gets.
          {showImages && ' Sections with an image idea get one illustration.'}
        </p>
      </div>

      <input
        value={title}
        maxLength={200}
        onChange={(e) => setTitle(e.target.value)}
        aria-label="Title"
        className={`${field} text-lg font-semibold`}
      />

      <ol className="space-y-3">
        {sections.map((s, i) => (
          <li key={i} className="border-line space-y-2 rounded-xl border p-3">
            <div className="flex items-center gap-2">
              <span className="text-muted w-6 text-center text-sm">{i + 1}</span>
              <input
                value={s.heading}
                maxLength={200}
                onChange={(e) => update(i, { heading: e.target.value })}
                placeholder="Section heading"
                aria-label={`Section ${i + 1} heading`}
                className={`${field} font-medium`}
              />
              <select
                value={s.depth}
                onChange={(e) => update(i, { depth: e.target.value as Depth })}
                aria-label={`Section ${i + 1} depth`}
                className={`${field} w-32`}
              >
                {DEPTHS.map((d) => (
                  <option key={d.value} value={d.value}>
                    {d.label}
                  </option>
                ))}
              </select>
              <div className="text-muted flex">
                <button
                  type="button"
                  aria-label="Move up"
                  disabled={i === 0}
                  onClick={() => move(i, -1)}
                  className="hover:text-fg p-1 disabled:opacity-30"
                >
                  <ArrowUpIcon width={15} height={15} />
                </button>
                <button
                  type="button"
                  aria-label="Move down"
                  disabled={i === sections.length - 1}
                  onClick={() => move(i, 1)}
                  className="hover:text-fg p-1 disabled:opacity-30"
                >
                  <ArrowDownIcon width={15} height={15} />
                </button>
                <button
                  type="button"
                  aria-label="Remove section"
                  disabled={sections.length === 1}
                  onClick={() => setSections((list) => list.filter((_, n) => n !== i))}
                  className="p-1 hover:text-red-400 disabled:opacity-30"
                >
                  <TrashIcon width={15} height={15} />
                </button>
              </div>
            </div>
            <textarea
              rows={Math.max(2, s.points.split('\n').length)}
              value={s.points}
              onChange={(e) => update(i, { points: e.target.value })}
              placeholder="Key points, one per line"
              aria-label={`Section ${i + 1} key points`}
              className={`${field} ml-8 w-[calc(100%-2rem)] resize-y`}
            />
            <div className="text-muted ml-8 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
              {s.source_ids.length > 0 && <span>Sources: {s.source_ids.join(', ')}</span>}
              {showImages && (
                <label className="flex min-w-60 flex-1 items-center gap-1.5">
                  <ImageIcon width={14} height={14} />
                  <input
                    value={s.image_prompt ?? ''}
                    maxLength={300}
                    onChange={(e) => update(i, { image_prompt: e.target.value })}
                    placeholder={
                      imageCount >= 4 && !s.image_prompt ? 'Max 4 images' : 'Image idea (optional)'
                    }
                    disabled={imageCount >= 4 && !s.image_prompt}
                    className="placeholder:text-muted text-fg flex-1 bg-transparent py-1 outline-none disabled:opacity-40"
                  />
                </label>
              )}
            </div>
          </li>
        ))}
      </ol>

      <button
        type="button"
        disabled={sections.length >= MAX_SECTIONS}
        onClick={() => setSections((list) => [...list, { ...emptySection(), points: '' }])}
        className="text-muted hover:text-fg hover:bg-hover flex items-center gap-2 rounded-lg px-3 py-2 text-sm transition disabled:opacity-40"
      >
        <PlusIcon width={15} height={15} /> Add section
      </button>

      {blog.sources.length > 0 && (
        <details className="border-line rounded-xl border p-3 text-sm">
          <summary className="cursor-pointer font-medium">
            {blog.sources.length} sources found
          </summary>
          <ol className="mt-2 space-y-1">
            {blog.sources.map((src) => (
              <li key={src.id} className="text-muted">
                [{src.id}]{' '}
                <a
                  href={src.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-blue-400 hover:underline"
                >
                  {src.title}
                </a>
              </li>
            ))}
          </ol>
        </details>
      )}

      <div className="bg-surface sticky bottom-0 flex justify-end gap-3 py-3">
        <button
          type="button"
          disabled={!valid || pending}
          onClick={approve}
          className="bg-fg text-surface rounded-xl px-5 py-2.5 text-sm font-semibold transition hover:opacity-90 disabled:opacity-40"
        >
          {pending ? 'Starting…' : 'Approve & write'}
        </button>
      </div>
    </div>
  );
}
