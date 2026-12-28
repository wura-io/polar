import { Box } from '@/components/Shared/Box'
import { Text } from '@/components/Shared/Text'
import { useNetSales } from '@/hooks/polar/finance'
import { OrganizationContext } from '@/providers/OrganizationProvider'
import { formatCurrency } from '@polar-sh/currency'
import { useContext } from 'react'

export const SalesSummary = ({ loading }: { loading?: boolean }) => {
  const { organization } = useContext(OrganizationContext)
  const { data, isError, isPending } = useNetSales(organization?.id)
  return (
    <Box flexDirection="column" gap="spacing-4">
      <Text variant="body" color="subtext">
        Net sales {data ? `${data.start.slice(0, 7)} UTC` : null}
      </Text>
      {isPending || loading ? <Text>Loading sales...</Text> : null}
      {isError ? <Text>Sales unavailable</Text> : null}
      {!isError && data?.items.length === 0 ? <Text>No activity</Text> : null}
      {isError
        ? null
        : data?.items.map((item) => (
            <Box
              key={`${item.processor}:${item.connection_id}:${item.currency}`}
            >
              <Text>
                {item.currency.toUpperCase()} / {item.processor}{' '}
                {item.connection_id?.slice(-6)}
              </Text>
              <Text variant="headline">
                {item.net_sales === null
                  ? 'Incomplete history'
                  : formatCurrency('accounting')(item.net_sales, item.currency)}
              </Text>
            </Box>
          ))}
    </Box>
  )
}
