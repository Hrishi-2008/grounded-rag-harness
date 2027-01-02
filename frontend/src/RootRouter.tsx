import { Suspense, lazy, useEffect, useState } from 'react';

const LazyLandingPage = lazy(() => import('./landing/LandingPage'));
const LazyApp = lazy(() => import('./App'));

function normalizeRoute(pathname: string): '/' | '/app' {
  if (pathname === '/' || pathname === '') return '/';
  if (pathname === '/app' || pathname.startsWith('/app/')) return '/app';
  return '/';
}

export function RootRouter() {
  const [path, setPath] = useState<'/' | '/app'>(() => {
    const raw = window.location.pathname;
    const normalized = normalizeRoute(raw);
    if (raw !== normalized && !(raw.startsWith('/app/') && normalized === '/app')) {
      window.history.replaceState(null, '', normalized);
    }
    return normalized;
  });

  useEffect(() => {
    const onPop = () => {
      const normalized = normalizeRoute(window.location.pathname);
      if (window.location.pathname !== normalized && !window.location.pathname.startsWith('/app/')) {
        window.history.replaceState(null, '', normalized);
      }
      setPath(normalized);
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const navigate = (next: string) => {
    const normalized = normalizeRoute(next);
    if (window.location.pathname !== normalized) {
      window.history.pushState(null, '', normalized);
    }
    setPath(normalized);
    window.scrollTo({ top: 0, behavior: 'auto' });
  };

  return (
    <Suspense
      fallback={
        <div
          style={{
            minHeight: '100dvh',
            width: '100%',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontFamily: 'var(--font-mono)',
            fontSize: 12,
            color: 'var(--text-muted)',
            background: 'var(--shell-bg)',
          }}
        >
          Loading Grounded RAG Harness…
        </div>
      }
    >
      {path === '/app' ? (
        <LazyApp onNavigateExternal={navigate} />
      ) : (
        <LazyLandingPage onNavigateApp={navigate} />
      )}
    </Suspense>
  );
}
