'use client'

import { extractApiErrorMessage } from '@/utils/api/errors'
import { api } from '@/utils/client'
import { unwrap } from '@polar-sh/client'
import { Alert, Button, Checkbox, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import {
  CredentialField,
  PaymentProviderCard,
  PaymentProviderForm,
} from './PaymentProviderForm'

const endpoint = '/v1/organizations/{id}/payment-providers/abacatepay'

export default function AbacatePaySettings({
  organizationId,
  active,
  disabled,
  sandbox,
}: {
  organizationId: string
  active: boolean
  disabled: boolean
  sandbox: boolean
}) {
  const form = useRef<HTMLFormElement>(null)
  const [renewals, setRenewals] = useState(false)
  const [editing, setEditing] = useState(false)
  const queryClient = useQueryClient()
  const queryKey = [
    'payment-providers',
    organizationId,
    sandbox ? 'sandbox' : 'production',
  ]
  const params = { path: { id: organizationId } }
  const settings = useQuery({
    queryKey: [...queryKey, 'abacatepay'],
    queryFn: () => unwrap(api.GET(endpoint, { params })),
    enabled: active,
  })
  const action = useMutation({
    mutationFn: async (kind: 'save' | 'test') => {
      const fields = form.current && new FormData(form.current)
      const body = fields
        ? {
            api_key: String(fields.get('api_key')).trim(),
            public_key: String(fields.get('public_key')).trim(),
            webhook_secret: String(fields.get('webhook_secret')).trim(),
            off_session: renewals,
          }
        : undefined
      const result =
        kind === 'save' && body
          ? await api.PUT(endpoint, { params, body })
          : await api.POST(
              '/v1/organizations/{id}/payment-providers/abacatepay/test',
              { params, body },
            )
      if (result.error) throw new Error(extractApiErrorMessage(result.error))
      return result.data
    },
    onSuccess: async (data, kind) => {
      if (kind === 'save') {
        setEditing(false)
        queryClient.setQueryData([...queryKey, 'abacatepay'], data)
        await queryClient.invalidateQueries({ queryKey })
      }
    },
  })
  const busy = disabled || action.isPending || (active && !settings.data)
  return (
    <PaymentProviderCard
      provider="AbacatePay"
      active={active}
      sandbox={sandbox}
      description={
        <>
          {active &&
            settings.data &&
            `Store ending in ${settings.data.account_suffix}. ${settings.data.off_session ? 'Monthly and yearly card renewals enabled.' : 'One-time card payments only.'} `}
          {sandbox
            ? 'Use both keys from the same test store with transparent card payments enabled. No money will move.'
            : 'Use both live keys from the same store with transparent card payments enabled. Saving enables real card charges.'}
        </>
      }
    >
      {active && settings.isError && (
        <Alert
          variant="danger"
          title="Could not load the connected store"
          actions={[{ text: 'Retry', onClick: () => void settings.refetch() }]}
        />
      )}
      {active && settings.data?.webhook_url && (
        <Box flexDirection="column" gap="s">
          <CredentialField
            label="Webhook URL"
            readOnly
            value={settings.data.webhook_url}
            onFocus={(e) => e.target.select()}
          />
          <Text variant="caption" color="muted">
            Send transparent card events to this URL using the same webhook
            secret.
          </Text>
        </Box>
      )}
      {editing ? (
        <PaymentProviderForm
          ref={form}
          provider="AbacatePay"
          active={active}
          disabled={busy}
          pending={action.isPending ? action.variables : undefined}
          onChange={() => action.reset()}
          onSave={() => action.mutate('save')}
          onTest={() => action.mutate('test')}
          onCancel={() => {
            action.reset()
            setEditing(false)
          }}
        >
          <CredentialField
            label={sandbox ? 'Sandbox API key' : 'Production API key'}
            name="api_key"
            type="password"
            autoComplete="new-password"
            required
            readOnly={busy}
          />
          <CredentialField
            label="Public key"
            name="public_key"
            autoComplete="off"
            required
            readOnly={busy}
          />
          <CredentialField
            label="Webhook secret"
            name="webhook_secret"
            type="password"
            autoComplete="new-password"
            minLength={32}
            maxLength={255}
            required
            readOnly={busy}
            aria-describedby="abacatepay-webhook-hint"
          />
          <Text id="abacatepay-webhook-hint" variant="caption" color="muted">
            Use the same secret (32 to 255 characters) in AbacatePay for
            transparent card events.
            {!active && ' The webhook URL appears after saving.'}
          </Text>
          <Box as="label" display="flex" alignItems="start" gap="s">
            <Checkbox
              checked={renewals}
              onCheckedChange={(checked) => {
                action.reset()
                setRenewals(checked === true)
              }}
              disabled={busy}
            />
            <Text as="span" variant="caption">
              {sandbox
                ? "Enable test renewals with the buyer's saved card."
                : 'AbacatePay has authorized this store to charge saved cards for automatic renewals. Enable renewals with buyer consent.'}
            </Text>
          </Box>
        </PaymentProviderForm>
      ) : (
        <Box gap="s" flexWrap="wrap">
          {active && (
            <Button disabled={busy} onClick={() => action.mutate('test')}>
              Test connection
            </Button>
          )}
          <Button
            disabled={busy}
            variant={active ? 'secondary' : 'default'}
            onClick={() => {
              action.reset()
              setRenewals(active && !!settings.data?.off_session)
              setEditing(true)
            }}
          >
            {active ? 'Rotate credentials' : 'Connect AbacatePay'}
          </Button>
        </Box>
      )}
      {action.isError && (
        <Alert variant="danger" title={action.error.message} />
      )}
      {action.isSuccess && (
        <Alert
          variant="success"
          title={
            action.variables === 'test'
              ? `API access verified for store ending in ${action.data.account_suffix}.`
              : 'AbacatePay credentials saved.'
          }
        />
      )}
    </PaymentProviderCard>
  )
}
