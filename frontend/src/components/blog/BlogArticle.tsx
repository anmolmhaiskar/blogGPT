import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { mediaUrl } from '../../api/blogs';

/** The finished post: Markdown from the server (headings, [n] citation links, pictures). */
export default function BlogArticle({ markdown }: { markdown: string }) {
  return (
    <article className="prose prose-invert prose-lg prose-headings:tracking-tight prose-a:text-blue-400 prose-img:rounded-xl prose-img:w-full prose-table:text-sm prose-th:border prose-th:border-line prose-th:px-3 prose-th:py-2 prose-td:border prose-td:border-line prose-td:px-3 prose-td:py-2 prose-code:rounded prose-code:bg-elevated prose-code:px-1.5 prose-code:py-0.5 prose-code:before:content-none prose-code:after:content-none max-w-none break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          img: ({ src, alt }) => (
            <img
              src={mediaUrl(typeof src === 'string' ? src : undefined)}
              alt={alt ?? ''}
              loading="lazy"
            />
          ),
          a: ({ href, children }) => {
            // Citation links look like [1]: keep them small, like footnotes.
            const isCitation = /^\[\d+\]$/.test(String(children));
            return (
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                className={isCitation ? 'align-super text-xs no-underline' : undefined}
              >
                {children}
              </a>
            );
          },
        }}
      >
        {markdown}
      </ReactMarkdown>
    </article>
  );
}
