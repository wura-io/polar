'use client'

import { extractApiErrorMessage } from '@/utils/api/errors'
import { api } from '@/utils/client'
import { schemas, unwrap } from '@polar-sh/client'
import { Alert, Button, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import AbacatePaySettings from './AbacatePaySettings'
import AsaasCredentialFields from './AsaasCredentialFields'
import MercadoPagoConnection from './MercadoPagoConnection'
import { SettingsSection } from './SettingsGroup'

const endpoint = '/v1/organizations/{id}/payment-providers/'
type Action = 'test' | 'asaas' | 'disconnect'

export default function PaymentProviders({
  organization,
}: {
  organization: schemas['Organization']
}) {
  const queryClient = useQueryClient()
  const queryKey = ['payment-providers', organization.id]
  const params = { path: { id: organization.id } }
  const settings = useQuery({
    queryKey,
    queryFn: () => unwrap(api.GET(endpoint, { params })),
  })
  const [editing, setEditing] = useState(false)
  const [switching, setSwitching] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  const action = useMutation({
    mutationFn: async (kind: Action) => {
      // Keep credentials out of the mutation cache and the settings query.
      const fields = form.current ? new FormData(form.current) : null
      const api_key = fields?.get('api_key')?.toString().trim() || undefined
      const webhook_secret =
        fields?.get('webhook_secret')?.toString().trim() || undefined
      const result =
        kind === 'test'
          ? await api.POST(
              '/v1/organizations/{id}/payment-providers/asaas/test',
              {
                params,
                body: { api_key },
              },
            )
          : await api.PUT(endpoint, {
              params,
              body:
                kind === 'disconnect'
                  ? { processor: null }
                  : { processor: 'asaas', api_key, webhook_secret },
            })
      if (result.error) {
        throw new Error(extractApiErrorMessage(result.error))
      }
      return result.data
    },
    onSuccess: (data, kind) => {
      if (kind !== 'test') {
        queryClient.setQueryData(queryKey, data)
        setEditing(false)
        setSwitching(false)
      }
    },
  })

  if (settings.isPending) return <Text color="muted">Loading providers...</Text>
  if (settings.isError) {
    return (
      <Alert
        variant="danger"
        title="Could not load payment providers"
        actions={[{ text: 'Retry', onClick: () => void settings.refetch() }]}
      />
    )
  }

  const { processor, account_suffix, environment } = settings.data
  const active = processor === 'asaas'
  const abacate = processor === 'abacatepay'
  const mercadoPago = processor === 'mercadopago'
  const provider = mercadoPago
    ? 'Mercado Pago'
    : abacate
      ? 'AbacatePay'
      : active
        ? 'Asaas'
        : null
  const sandbox = environment === 'sandbox'
  const cancel = () => {
    action.reset()
    setEditing(false)
    setSwitching(false)
  }

  return (
    <SettingsSection
      title={`Checkout for ${organization.name}`}
      description="Payments go directly to your connected account. Checkouts without a supported connection can only complete free purchases."
    >
      <Box
        flexDirection="column"
        gap="l"
        borderRadius="l"
        borderWidth={1}
        borderStyle="solid"
        borderColor="border-primary"
        padding="xl"
      >
        <Box alignItems="center" justifyContent="between" gap="m">
          <Text variant="heading-xs" as="h3">
            {provider
              ? `Connected to ${provider}`
              : 'No payment provider connected'}
          </Text>
          {provider ? (
            <Button
              size="sm"
              variant="secondary"
              disabled={action.isPending || editing || switching}
              onClick={() => {
                action.reset()
                setSwitching(true)
              }}
            >
              Disconnect
            </Button>
          ) : (
            <Text variant="caption">Free purchases only</Text>
          )}
        </Box>
        {switching && (
          <Alert
            variant="warning"
            title={`Disable ${provider} for this organization?`}
            description="Unpaid checkouts will need a new link. Payments already submitted will still be verified. Renewals won't switch accounts."
            actions={[
              {
                text: `Disconnect ${provider}`,
                loading: action.isPending,
                onClick: () => action.mutate('disconnect'),
              },
              { text: 'Cancel', disabled: action.isPending, onClick: cancel },
            ]}
          />
        )}
      </Box>
      <AbacatePaySettings
        organizationId={organization.id}
        active={abacate}
        disabled={
          mercadoPago || active || switching || editing || action.isPending
        }
        sandbox={sandbox}
      />
      {!active && !abacate && (
        <MercadoPagoConnection
          key={processor}
          sandbox={sandbox}
          organizationId={organization.id}
          accountSuffix={mercadoPago ? account_suffix : null}
          disabled={action.isPending || switching || editing}
        />
      )}
      <Box
        flexDirection="column"
        gap="l"
        borderRadius="l"
        borderWidth={1}
        borderStyle="solid"
        borderColor="border-primary"
        padding="xl"
      >
        <Box alignItems="center" justifyContent="between" gap="m">
          <Text variant="heading-xs" as="h3">
            Asaas
          </Text>
          <Text variant="caption">
            {sandbox ? 'Sandbox' : 'Production'}
            {active && ' / Default for BRL'}
          </Text>
        </Box>
        <Text color="muted" variant="caption">
          {active && `Account ending in ${account_suffix}. `}
          {sandbox
            ? 'Use test cards for BRL payments. Recurring payments require server-side enablement. No money will move.'
            : 'Asaas payments are not available in production yet.'}
        </Text>
        {sandbox &&
          !mercadoPago &&
          (editing ? (
            <Box
              as="form"
              ref={form}
              flexDirection="column"
              gap="l"
              onChange={() => action.reset()}
              onSubmit={(event) => {
                event.preventDefault()
                action.mutate('asaas')
              }}
            >
              <AsaasCredentialFields
                active={active}
                pending={action.isPending}
              />
              <Box flexWrap="wrap" gap="s">
                <Button
                  type="submit"
                  disabled={action.isPending}
                  loading={action.isPending && action.variables === 'asaas'}
                >
                  {active ? 'Save credentials' : 'Use Asaas for BRL'}
                </Button>
                <Button
                  variant="secondary"
                  disabled={action.isPending}
                  onClick={() => {
                    if (form.current?.reportValidity()) action.mutate('test')
                  }}
                >
                  Test connection
                </Button>
                <Button
                  variant="ghost"
                  disabled={action.isPending}
                  onClick={cancel}
                >
                  Cancel
                </Button>
              </Box>
            </Box>
          ) : (
            <Box gap="s" flexWrap="wrap">
              {active && (
                <Button
                  disabled={switching}
                  loading={action.isPending && action.variables === 'test'}
                  onClick={() => action.mutate('test')}
                >
                  Test connection
                </Button>
              )}
              <Button
                variant={active ? 'secondary' : 'default'}
                disabled={action.isPending || switching || abacate}
                onClick={() => {
                  action.reset()
                  setEditing(true)
                }}
              >
                {active ? 'Rotate credentials' : 'Connect Asaas'}
              </Button>
            </Box>
          ))}
      </Box>
      <Box aria-live="polite" flexDirection="column">
        {action.isError && (
          <Alert variant="danger" title={action.error.message} />
        )}
        {action.isSuccess && (
          <Alert
            variant="success"
            title={
              action.variables === 'test'
                ? `Connected to Asaas account ending in ${action.data.account_suffix}.`
                : action.variables === 'disconnect'
                  ? 'Payment provider disconnected. Only free purchases are available.'
                  : 'Asaas credentials saved.'
            }
          />
        )}
      </Box>
    </SettingsSection>
  )
}
