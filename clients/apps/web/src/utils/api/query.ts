import { dashboardSegment, isSandboxRoute } from '@/utils/dashboardEnvironment'
import { hashKey, isServer, QueryClient } from '@tanstack/react-query'

function makeQueryClient(scope: string) {
  return new QueryClient({
    defaultOptions: {
      queries: {
        queryKeyHashFn: (key) => hashKey([scope, ...key]),
        // With SSR, we usually want to set some default staleTime
        // above 0 to avoid refetching immediately on the client
        staleTime: 60 * 1000,
      },
    },
  })
}

const browserClients = new Map<string, QueryClient>()

export function getQueryClient(
  pathname = isServer ? '' : window.location.pathname,
) {
  const segment = dashboardSegment(pathname)
  const scope = segment && isSandboxRoute(segment) ? segment : 'production'
  if (isServer) return makeQueryClient(scope)
  let client = browserClients.get(scope)
  if (!client) {
    client = makeQueryClient(scope)
    browserClients.set(scope, client)
  }
  return client
}
