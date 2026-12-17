const SUGGESTIONS = [
  'Explain how streaming responses work',
  'Write a Python function to merge two sorted lists',
  'Give me a 3-day plan to learn SQL',
  'Summarize the pros and cons of microservices',
];

export default function EmptyState({ onPick }: { onPick: (text: string) => void }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center px-4 pb-8">
      <h1 className="animate-rise text-3xl font-semibold tracking-tight">What can I help with?</h1>
      <div className="mt-8 grid w-full max-w-2xl grid-cols-1 gap-3 sm:grid-cols-2">
        {SUGGESTIONS.map((s, i) => (
          <button
            key={s}
            type="button"
            onClick={() => onPick(s)}
            style={{ animationDelay: `${i * 60}ms` }}
            className="animate-rise border-line text-muted hover:bg-hover hover:text-fg rounded-2xl border px-4 py-3 text-left text-sm transition"
          >
            {s}
          </button>
        ))}
      </div>
    </div>
  );
}
