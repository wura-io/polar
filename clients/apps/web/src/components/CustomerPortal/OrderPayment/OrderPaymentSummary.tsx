import { isReactivationOrder } from '@/utils/order'
import { type schemas } from '@polar-sh/client'
import { formatCurrency } from '@polar-sh/currency'
import { Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import {
  PortalDivider,
  PortalRow,
  PortalRows,
  PortalText,
} from '../PortalPrimitives'
import { OrderPaymentCard } from './OrderPaymentCard'

export const OrderPaymentSummary = ({
  order,
}: {
  order: schemas['CustomerOrder']
}) => {
  const format = (amount: number) =>
    formatCurrency('compact')(amount, order.currency)
  const caption =
    order.status === 'pending' && !isReactivationOrder(order)
      ? `Overdue since ${new Date(order.created_at).toLocaleDateString('en-US', { dateStyle: 'medium' })}`
      : 'Amount due'

  return (
    <OrderPaymentCard rowGap="2xl">
      <Box flexDirection="column" rowGap="xs">
        <Text variant="heading-l" as="h1">
          {format(order.due_amount)}
        </Text>
        <PortalText tone="secondary">{caption}</PortalText>
      </Box>

      <Box flexDirection="column" rowGap="l">
        <PortalRows>
          {order.items.map((item) => (
            <PortalRow
              key={item.id}
              label={item.label}
              value={format(item.amount)}
              numeric
            />
          ))}
        </PortalRows>
        <PortalDivider />
        <PortalRows>
          <PortalRow
            label="Subtotal"
            value={format(order.subtotal_amount)}
            numeric
          />
          {order.discount_amount > 0 && (
            <PortalRow
              label="Discount"
              value={format(-order.discount_amount)}
              numeric
            />
          )}
        </PortalRows>
        <PortalRow
          label="Total due"
          value={format(order.due_amount)}
          emphasis
          numeric
        />
      </Box>
    </OrderPaymentCard>
  )
}
