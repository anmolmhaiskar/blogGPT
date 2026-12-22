import { useState, type ReactNode } from 'react';
import type { BlogFormat, BlogOptions, Creativity, Length } from '../../types/blog';
import { ImageIcon } from '../icons';

const AUDIENCES = ['general readers', 'beginners', 'practitioners', 'experts', 'business leaders'];
const TONES = ['conversational', 'friendly', 'professional', 'witty', 'academic', 'persuasive'];
const LENGTHS: { value: Length; label: string; hint: string }[] = [
  { value: 'short', label: 'Short', hint: '~600 words' },
  { value: 'medium', label: 'Medium', hint: '~1,200 words' },
  { value: 'long', label: 'Long', hint: '~2,000 words' },
];
const FORMATS: { value: BlogFormat; label: string }[] = [
  { value: 'explainer', label: 'Explainer' },
  { value: 'how_to', label: 'How-to guide' },
  { value: 'listicle', label: 'List post' },
  { value: 'comparison', label: 'Comparison' },
  { value: 'opinion', label: 'Opinion' },
];
const CREATIVITY: { value: Creativity; label: string }[] = [
  { value: 'precise', label: 'Precise' },
  { value: 'balanced', label: 'Balanced' },
  { value: 'creative', label: 'Creative' },
];
const MAX_KEYWORDS = 10;

const field =
  'bg-elevated ring-line placeholder:text-muted w-full rounded-lg px-3 py-2 text-sm ring-1 outline-none focus:ring-white/25';

function Label({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm font-medium">
        {title} {hint && <span className="text-muted font-normal">· {hint}</span>}
      </span>
      {children}
    </label>
  );
}

function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: { value: T; label: string; hint?: string }[];
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="ring-line flex gap-1 rounded-lg p-1 ring-1"
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          onClick={() => onChange(o.value)}
          className={`flex-1 rounded-md px-2 py-1.5 text-sm transition ${
            value === o.value ? 'bg-elevated text-fg' : 'text-muted hover:text-fg'
          }`}
        >
          {o.label}
          {o.hint && <span className="text-muted block text-[11px]">{o.hint}</span>}
        </button>
      ))}
    </div>
  );
}

function Toggle({
  checked,
  onChange,
  title,
  hint,
  icon,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  title: string;
  hint: string;
  icon?: ReactNode;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      className={`flex w-full items-start gap-3 rounded-xl border p-3 text-left transition ${
        checked ? 'border-white/30 bg-white/5' : 'border-line hover:bg-hover'
      }`}
    >
      <span
        className={`mt-0.5 flex h-5 w-9 shrink-0 items-center rounded-full p-0.5 transition ${
          checked ? 'bg-emerald-500' : 'bg-white/15'
        }`}
      >
        <span
          className={`size-4 rounded-full bg-white transition ${checked ? 'translate-x-4' : ''}`}
        />
      </span>
      <span>
        <span className="flex items-center gap-1.5 text-sm font-medium">
          {icon} {title}
        </span>
        <span className="text-muted block text-xs">{hint}</span>
      </span>
    </button>
  );
}

interface Props {
  pending: boolean;
  onCreate: (topic: string, options: Partial<BlogOptions>) => void;
}

export default function NewBlogForm({ pending, onCreate }: Props) {
  const [topic, setTopic] = useState('');
  const [audience, setAudience] = useState('general readers');
  const [tone, setTone] = useState('conversational');
  const [length, setLength] = useState<Length>('medium');
  const [format, setFormat] = useState<BlogFormat>('explainer');
  const [creativity, setCreativity] = useState<Creativity>('balanced');
  const [keywords, setKeywords] = useState('');
  const [citations, setCitations] = useState(true);
  const [images, setImages] = useState(false);

  const keywordList = keywords
    .split(',')
    .map((k) => k.trim())
    .filter(Boolean)
    .slice(0, MAX_KEYWORDS);
  const ready = topic.trim().length >= 3 && !pending;

  const submit = () => {
    if (!ready) return;
    onCreate(topic.trim(), {
      audience: audience.trim() || 'general readers',
      tone: tone.trim() || 'conversational',
      length,
      format,
      creativity,
      keywords: keywordList,
      citations,
      images,
    });
  };

  return (
    <form
      className="mx-auto w-full max-w-2xl space-y-6 px-4 py-10"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">New blog post</h1>
        <p className="text-muted mt-1 text-sm">
          The AI researches the web and drafts an outline for you to check. Then it writes the post
          and you approve, edit or reject it.
        </p>
      </div>

      <Label title="Topic">
        <textarea
          autoFocus
          rows={2}
          maxLength={300}
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder="e.g. How vector databases work"
          className={`${field} resize-none text-base`}
        />
      </Label>

      <div className="grid gap-4 sm:grid-cols-2">
        <Label title="Audience" hint="pick or type">
          <input
            list="blog-audiences"
            maxLength={100}
            value={audience}
            onChange={(e) => setAudience(e.target.value)}
            className={field}
          />
          <datalist id="blog-audiences">
            {AUDIENCES.map((a) => (
              <option key={a} value={a} />
            ))}
          </datalist>
        </Label>
        <Label title="Tone" hint="pick or type">
          <input
            list="blog-tones"
            maxLength={100}
            value={tone}
            onChange={(e) => setTone(e.target.value)}
            className={field}
          />
          <datalist id="blog-tones">
            {TONES.map((t) => (
              <option key={t} value={t} />
            ))}
          </datalist>
        </Label>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <Label title="Length">
          <Segmented label="Length" value={length} options={LENGTHS} onChange={setLength} />
        </Label>
        <Label title="Format">
          <select
            value={format}
            onChange={(e) => setFormat(e.target.value as BlogFormat)}
            className={field}
          >
            {FORMATS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </Label>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <Label title="Creativity">
          <Segmented
            label="Creativity"
            value={creativity}
            options={CREATIVITY}
            onChange={setCreativity}
          />
        </Label>
        <Label title="Keywords" hint={`comma-separated, up to ${MAX_KEYWORDS}`}>
          <input
            value={keywords}
            onChange={(e) => setKeywords(e.target.value)}
            placeholder="embeddings, similarity search"
            className={field}
          />
        </Label>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <Toggle
          checked={citations}
          onChange={setCitations}
          title="Citations"
          hint="Link facts to their sources [1] and add a References list."
        />
        <Toggle
          checked={images}
          onChange={setImages}
          icon={<ImageIcon width={15} height={15} />}
          title="Images"
          hint="Up to 4 AI illustrations, placed where they explain the text. A few cents each."
        />
      </div>

      <button
        type="submit"
        disabled={!ready}
        className="bg-fg text-surface w-full rounded-xl py-3 text-sm font-semibold transition hover:opacity-90 disabled:opacity-40"
      >
        {pending ? 'Starting…' : 'Research & outline'}
      </button>
    </form>
  );
}
