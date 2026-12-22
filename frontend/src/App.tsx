import { useEffect, useState } from 'react';
import BlogsApp from './components/blog/BlogsApp';
import ChatApp from './components/ChatApp';
import type { Mode } from './components/ModeSwitch';

const modeFromHash = (): Mode => (window.location.hash === '#blogs' ? 'blogs' : 'chat');

/** Two tools in one app: Chat and the Blog writer. The URL hash (#blogs) keeps the choice. */
export default function App() {
  const [mode, setMode] = useState<Mode>(modeFromHash);

  useEffect(() => {
    const onHash = () => setMode(modeFromHash());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const change = (next: Mode) => {
    window.location.hash = next === 'blogs' ? 'blogs' : '';
    setMode(next);
  };

  return mode === 'blogs' ? <BlogsApp onMode={change} /> : <ChatApp onMode={change} />;
}
