'use client'

import { downloadExport } from '@/components/Export/utils'
import { getServerURL } from '@/utils/api'
import { api } from '@/utils/client'
import { unwrap } from '@polar-sh/client'
import { formatCurrency } from '@polar-sh/currency'
import { Alert, Button, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

export const NetSales = ({
  organizationId,
  compact = false,
}: {
  organizationId: string
  compact?: boolean
}) => {
  const [month, setMonth] = useState(() => new Date().toISOString().slice(0, 7))
  const [year, number] = month.split('-').map(Number)
  const shift = (offset: number) =>
    new Date(Date.UTC(year, number - 1 + offset, 1)).toISOString()
  const start = shift(0)
  const end = shift(1)
  const query = { organization_id: organizationId, start, end }
  const exportReport = (detail: 'export' | 'activity') => {
    const url = new URL(
      `${getServerURL()}/v1/metrics/net-sales/${detail}`,
      window.location.origin,
    )
    url.search = new URLSearchParams(query).toString()
    return downloadExport(
      url,
      detail === 'export' ? 'net-sales.csv' : 'net-sales-activity.csv',
    )
  }
  const { data, isPending, isError } = useQuery({
    queryKey: ['net-sales', organizationId, start, end],
    queryFn: () =>
      unwrap(
        api.GET('/v1/metrics/net-sales', {
          params: { query },
        }),
      ),
    retry: false,
  })

  return (
    <Box flexDirection="column" gap="l" paddingBottom="xl">
      <Box alignItems="center" gap="m" flexWrap="wrap">
        {!compact && (
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setMonth(shift(-1).slice(0, 7))}
          >
            Previous
          </Button>
        )}
        <Text color="muted">{month} UTC</Text>
        {!compact && (
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setMonth(end.slice(0, 7))}
          >
            Next
          </Button>
        )}
        {!compact && (
          <Button
            size="sm"
            variant="secondary"
            disabled={!data || isError}
            onClick={() => exportReport('export')}
          >
            Export CSV
          </Button>
        )}
        {!compact && (
          <Button
            size="sm"
            variant="secondary"
            disabled={!data || isError}
            onClick={() => exportReport('activity')}
          >
            Activity CSV
          </Button>
        )}
      </Box>
      {isPending && <Text>Loading sales...</Text>}
      {isError && <Alert variant="danger" title="Sales unavailable" />}
      {!isError && data?.items.length === 0 && (
        <Text>No activity in this period.</Text>
      )}
      {!isError &&
        data?.items.map((item) => {
          const amount = (value: number | null) =>
            value === null
              ? 'Unavailable'
              : formatCurrency('accounting')(value, item.currency)
          return (
            <Box
              key={`${item.processor}:${item.connection_id}:${item.currency}`}
              flexDirection="column"
              gap="s"
              borderTopWidth={1}
              borderStyle="solid"
              borderColor="border-secondary"
              paddingTop="m"
            >
              <Text color="muted">
                {item.currency.toUpperCase()} / {item.processor}{' '}
                {item.connection_id?.slice(-6)}
              </Text>
              <Text variant="heading-m" tabularNums>
                {amount(item.net_sales)}
              </Text>
              {item.incomplete_payments > 0 && (
                <Text>
                  Incomplete history: {item.incomplete_payments} payments need
                  reconciliation.
                </Text>
              )}
              {!compact && item.sales_count > 0 && (
                <Text color="muted">
                  Fees reported for {item.sales_with_fee} of {item.sales_count}{' '}
                  sales
                  {item.sales_with_fee < item.sales_count &&
                    ` (${amount(item.known_gateway_fees)} known)`}
                </Text>
              )}
              {!compact &&
                Object.entries({
                  'Confirmed sales': item.confirmed_sales,
                  'Discounts already applied': item.discounts,
                  Refunds: item.refunds,
                  'Chargeback losses': item.chargeback_losses,
                  Reversals: item.reversals,
                  'Provider fees': item.gateway_fees,
                  'Dispute fees': item.dispute_fees,
                  'Fee refunds': item.fee_refunds,
                  'Net provider fees': item.net_gateway_fees,
                  'After fees': item.after_fees,
                  'Currently disputed': item.open_disputes,
                  'Pending refunds': item.pending_refunds,
                }).map(([label, value]) => (
                  <Box key={label} justifyContent="between">
                    <Text color="muted">{label}</Text>
                    <Text tabularNums>{amount(value)}</Text>
                  </Box>
                ))}
            </Box>
          )
        })}
      <Text color="muted">
        Sales before provider fees. Check settlement with your provider.
      </Text>
    </Box>
  )
}
