import { type Client, type schemas } from '@polar-sh/client'
import { formatCurrency } from '@polar-sh/currency'
import { Alert, Button, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useState } from 'react'
import {
  ConfirmingPaymentAlert,
  UnconfirmedPaymentAlert,
} from './OrderPaymentAlerts'
import { OrderPaymentCard } from './OrderPaymentCard'
import { OrderPaymentSummary } from './OrderPaymentSummary'
import { useHandleOrderPaid } from './useHandleOrderPaid'
import { useOrderPayment } from './useOrderPayment'

export const CardRenewal = ({
  api,
  order,
  doneHref,
}: {
  api: Client
  order: schemas['CustomerOrder']
  doneHref: string
}) => {
  const [replacement, setReplacement] =
    useState<schemas['CustomerOrderPayAsaas']['replacement']>(null)
  const onSucceeded = useHandleOrderPaid(order, doneHref)
  const mercadoPago =
    order.payment_processor_metadata.processor === 'mercadopago'
  const abacate = order.payment_processor_metadata.processor === 'abacatepay'
  const sandbox =
    (!abacate && !mercadoPago) ||
    order.payment_processor_metadata.environment !== 'production'
  const { state, payAsaas, payAbacatePay, payMercadoPago, clearError } =
    useOrderPayment({
      api,
      orderId: order.id,
      onSucceeded,
      processing:
        order.payment_processor_metadata.intent_status === 'processing',
    })
  const busy = state.status !== 'idle' && state.status !== 'failed'
  return (
    <Box flexDirection="column" rowGap="xl">
      <OrderPaymentSummary order={order} />
      <OrderPaymentCard rowGap="l">
        <Text variant="heading-xs">
          Renew with{' '}
          {mercadoPago ? 'Mercado Pago' : abacate ? 'AbacatePay' : 'Asaas'}
          {sandbox && ' · Sandbox'}
        </Text>
        <Text color="muted">
          Pay this invoice with your subscription card.
          {!abacate &&
            !mercadoPago &&
            ' You can replace it with a test card for this and future invoices.'}{' '}
          {sandbox && 'No real money will move.'}
        </Text>
        {state.status === 'unconfirmed' ? (
          <UnconfirmedPaymentAlert />
        ) : busy ? (
          <ConfirmingPaymentAlert />
        ) : (
          <>
            {state.status === 'failed' && (
              <Alert
                variant="danger"
                title="Payment failed"
                description={state.error}
              />
            )}
            {!abacate && !mercadoPago && (
              <Box
                flexDirection="column"
                gap="s"
                role="group"
                aria-label="Subscription card"
              >
                {([null, 'visa', 'mastercard'] as const).map((card) => (
                  <Button
                    key={card ?? 'saved'}
                    variant={replacement === card ? 'default' : 'secondary'}
                    aria-pressed={replacement === card}
                    onClick={() => {
                      clearError()
                      setReplacement(card)
                    }}
                  >
                    {card === null
                      ? 'Use saved card'
                      : card === 'visa'
                        ? 'Replace with Visa ending in 2220'
                        : 'Replace with Mastercard ending in 8275'}
                  </Button>
                ))}
              </Box>
            )}
            <Button
              onClick={() =>
                void (mercadoPago
                  ? payMercadoPago()
                  : abacate
                    ? payAbacatePay()
                    : payAsaas(replacement))
              }
            >
              {replacement ? 'Save card and pay' : 'Pay'}{' '}
              {formatCurrency('compact')(order.due_amount, order.currency)}
            </Button>
          </>
        )}
      </OrderPaymentCard>
    </Box>
  )
}
