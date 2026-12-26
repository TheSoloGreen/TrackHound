import { useEffect, useState, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

function createClient() {
  return new QueryClient({ defaultOptions: { queries: { staleTime: 60000, retry: 1 } } })
}

// A different session must not inherit cached media, component state, previews,
// or the results of requests that started under the previous account.
export default function SessionProvider({children}: {children: ReactNode}) {
  const [session, setSession] = useState(() => ({client: createClient(), revision: 0}))
  useEffect(() => {
    function reset(event: StorageEvent) {
      if (event.key !== 'token' && event.key !== null && event.key !== 'trackhound-auth-policy') return
      session.client.clear()
      setSession({client: createClient(), revision: session.revision + 1})
    }
    // Cross-tab changes, local logout, and the expired-session interceptor.
    window.addEventListener('storage', reset)
    return () => window.removeEventListener('storage', reset)
  }, [session])

  return <QueryClientProvider key={session.revision} client={session.client}>{children}</QueryClientProvider>
}
