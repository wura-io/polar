'use client'

import { extractApiErrorMessage } from '@/utils/api/errors'
import { api } from '@/utils/client'
import { isSandboxRoute } from '@/utils/dashboardEnvironment'
import { schemas, unwrap } from '@polar-sh/client'
import { Alert, Button, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import AbacatePaySettings from './AbacatePaySettings'
import AsaasCredentialFields from './AsaasCredentialFields'
import { DefaultPaymentProvider } from './DefaultPaymentProvider'
import MercadoPagoConnection from './MercadoPagoConnection'
import { PaymentProviderCard, PaymentProviderForm } from './PaymentProviderForm'
import { SettingsSection } from './SettingsGroup'

const endpoint = '/v1/organizations/{id}/payment-providers/'
type Action = 'test' | 'save'

export default function PaymentProviders({
  organization,
}: {
  organization: schemas['Organization']
}) {
  const queryClient = useQueryClient()
  const queryKey = [
    'payment-providers',
    organization.id,
    isSandboxRoute(organization.slug) ? 'sandbox' : 'production',
  ]
  const params = { path: { id: organization.id } }
  const settings = useQuery({
    queryKey,
    queryFn: () => unwrap(api.GET(endpoint, { params })),
  })
  const [editing, setEditing] = useState(false)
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
              body: { processor: 'asaas', api_key, webhook_secret },
            })
      if (result.error) {
        throw new Error(extractApiErrorMessage(result.error))
      }
      return result.data
    },
    onSuccess: async (_, kind) => {
      if (kind !== 'test') {
        await queryClient.invalidateQueries({ queryKey })
        setEditing(false)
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

  const { connections, environment } = settings.data
  const asaas = connections.find((item) => item.processor === 'asaas')
  const active = !!asaas
  const abacate = connections.some((item) => item.processor === 'abacatepay')
  const mercadoPago = connections.find(
    (item) => item.processor === 'mercadopago',
  )
  const sandbox = environment === 'sandbox'
  const cancel = () => {
    action.reset()
    setEditing(false)
  }

  return (
    <SettingsSection
      title={`Checkout for ${organization.name}`}
      description="Payments go directly to your connected account. Checkouts without a supported connection can only complete free purchases."
    >
      <DefaultPaymentProvider
        organizationId={organization.id}
        settings={settings.data}
        disabled={editing || action.isPending}
      />
      <AbacatePaySettings
        organizationId={organization.id}
        active={abacate}
        disabled={editing || action.isPending}
        sandbox={sandbox}
      />
      <MercadoPagoConnection
        sandbox={sandbox}
        organizationId={organization.id}
        accountSuffix={mercadoPago?.account_suffix ?? null}
        disabled={action.isPending || editing}
      />
      <PaymentProviderCard
        provider="Asaas"
        active={active}
        sandbox={sandbox}
        description={
          <>
            {active && `Account ending in ${asaas.account_suffix}. `}
            {sandbox
              ? 'Use test cards for BRL payments. Recurring payments require server-side enablement. No money will move.'
              : 'Asaas payments are not available in production yet.'}
          </>
        }
      >
        {sandbox &&
          (editing ? (
            <PaymentProviderForm
              ref={form}
              provider="Asaas"
              active={active}
              pending={action.isPending ? action.variables : undefined}
              onChange={() => action.reset()}
              onSave={() => action.mutate('save')}
              onTest={() => action.mutate('test')}
              onCancel={cancel}
            >
              <AsaasCredentialFields
                active={active}
                pending={action.isPending}
              />
            </PaymentProviderForm>
          ) : (
            <Box gap="s" flexWrap="wrap">
              {active && (
                <Button
                  disabled={action.isPending}
                  loading={action.isPending && action.variables === 'test'}
                  onClick={() => action.mutate('test')}
                >
                  Test connection
                </Button>
              )}
              <Button
                variant={active ? 'secondary' : 'default'}
                disabled={action.isPending}
                onClick={() => {
                  action.reset()
                  setEditing(true)
                }}
              >
                {active ? 'Rotate credentials' : 'Connect Asaas'}
              </Button>
            </Box>
          ))}
      </PaymentProviderCard>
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
                : 'Asaas credentials saved.'
            }
          />
        )}
      </Box>
    </SettingsSection>
  )
}
