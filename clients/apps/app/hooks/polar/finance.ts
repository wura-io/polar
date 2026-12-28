import { usePolarClient } from '@/providers/PolarClientProvider'
import { unwrap } from '@polar-sh/client'
import { skipToken, useQuery } from '@tanstack/react-query'
import { useState } from 'react'

export const useNetSales = (organizationId?: string) => {
  const { polar } = usePolarClient()
  const [month] = useState(() => new Date().toISOString().slice(0, 7))
  const [year, number] = month.split('-').map(Number)
  const start = new Date(Date.UTC(year, number - 1, 1)).toISOString()
  const end = new Date(Date.UTC(year, number, 1)).toISOString()
  return useQuery({
    queryKey: ['net-sales', organizationId, start, end],
    queryFn: organizationId
      ? () =>
          unwrap(
            polar.GET('/v1/metrics/net-sales', {
              params: {
                query: { organization_id: organizationId, start, end },
              },
            }),
          )
      : skipToken,
    retry: false,
    throwOnError: false,
  })
}
