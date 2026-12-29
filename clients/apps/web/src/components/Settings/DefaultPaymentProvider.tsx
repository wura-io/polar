import { api } from '@/utils/client'
import { schemas, unwrap } from '@polar-sh/client'
import { Alert, Button, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

type Selection = schemas['PaymentProviderSelection']
const names = {
  asaas: 'Asaas',
  abacatepay: 'AbacatePay',
  mercadopago: 'Mercado Pago',
}

export function DefaultPaymentProvider({
  organizationId,
  settings,
  disabled,
}: {
  organizationId: string
  settings: schemas['PaymentProviderOverview']
  disabled: boolean
}) {
  const [disconnect, setDisconnect] = useState<Selection['processor']>()
  const queryClient = useQueryClient()
  const select = useMutation({
    mutationFn: (body: Selection) =>
      unwrap(
        api.PATCH('/v1/organizations/{id}/payment-providers/', {
          params: { path: { id: organizationId } },
          body,
        }),
      ),
    onSuccess: async () => {
      setDisconnect(undefined)
      await queryClient.invalidateQueries({
        queryKey: ['payment-providers', organizationId],
      })
    },
  })
  const busy = disabled || select.isPending || !!disconnect
  return (
    <Box
      flexDirection="column"
      gap="m"
      borderRadius="l"
      borderWidth={1}
      borderStyle="solid"
      borderColor="border-primary"
      padding="xl"
    >
      <Text variant="heading-xs" as="h3">
        Default for new BRL checkouts
      </Text>
      {!settings.connections.length && (
        <Text color="muted">No provider connected. Free purchases only.</Text>
      )}
      {settings.connections.map(({ processor }) => {
        if (!processor || processor === 'stripe') return null
        const current = processor === settings.processor
        return (
          <Box key={processor} gap="s" alignItems="center" flexWrap="wrap">
            <Box flexGrow={1}>
              <Text>{names[processor]}</Text>
            </Box>
            {current ? (
              <Text variant="caption">Default</Text>
            ) : (
              <Button
                size="sm"
                variant="secondary"
                disabled={busy}
                onClick={() => select.mutate({ processor, action: 'default' })}
              >
                Make default
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              disabled={busy || (current && settings.connections.length > 1)}
              onClick={() => {
                select.reset()
                setDisconnect(processor)
              }}
            >
              Disconnect
            </Button>
          </Box>
        )
      })}
      {disconnect && (
        <Alert
          variant="warning"
          title={`Disconnect ${names[disconnect]}?`}
          description="Unpaid checkouts will need a new link. Payments already submitted will still be verified. Renewals won't switch accounts."
          actions={[
            {
              text: 'Disconnect',
              loading: select.isPending,
              onClick: () =>
                select.mutate({ processor: disconnect, action: 'disconnect' }),
            },
            {
              text: 'Cancel',
              disabled: select.isPending,
              onClick: () => {
                select.reset()
                setDisconnect(undefined)
              },
            },
          ]}
        />
      )}
      {select.isError && (
        <Alert variant="danger" title={select.error.message} />
      )}
    </Box>
  )
}
