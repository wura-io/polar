'use client'

import { extractApiErrorMessage } from '@/utils/api/errors'
import { api } from '@/utils/client'
import { Alert, Button, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import {
  CredentialField,
  PaymentProviderCard,
  PaymentProviderForm,
} from './PaymentProviderForm'

const fields = [
  ['seller_id', 'Seller ID'],
  ['application_id', 'Application ID'],
  ['public_key', 'Public key'],
  ['access_token', 'Access token'],
  ['webhook_secret', 'Webhook secret (optional)'],
] as const

export default function MercadoPagoConnection({
  organizationId,
  sandbox,
  accountSuffix,
  disabled,
}: {
  organizationId: string
  sandbox: boolean
  accountSuffix: string | null
  disabled: boolean
}) {
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  const action = useMutation({
    mutationFn: async (kind: 'save' | 'test') => {
      const inputs = new FormData(form.current!)
      const value = (key: string) => inputs.get(key)?.toString().trim() ?? ''
      const options = {
        params: { path: { id: organizationId } },
        body: {
          seller_id: value('seller_id'),
          application_id: value('application_id'),
          public_key: value('public_key'),
          access_token: value('access_token'),
          webhook_secret: value('webhook_secret') || undefined,
        },
      }
      const result =
        kind === 'test'
          ? await api.POST(
              '/v1/organizations/{id}/payment-providers/mercadopago/test',
              options,
            )
          : await api.PUT(
              '/v1/organizations/{id}/payment-providers/mercadopago',
              options,
            )
      if (result.error) throw new Error(extractApiErrorMessage(result.error))
      if (!result.data)
        throw new Error('Missing Mercado Pago connection status.')
      return result.data
    },
    onSuccess: async (_, kind) => {
      if (kind === 'save') {
        await queryClient.invalidateQueries({
          queryKey: ['payment-providers', organizationId],
        })
        setEditing(false)
      }
    },
  })
  return (
    <PaymentProviderCard
      provider="Mercado Pago"
      active={!!accountSuffix}
      sandbox={sandbox}
      description={
        <>
          {accountSuffix && `Seller ending in ${accountSuffix}. `}
          {sandbox
            ? 'Use the credentials under Test for a Brazilian seller. No money will move.'
            : 'Use production credentials for an approved Brazilian seller. Saving enables real card charges.'}{' '}
          Automatic payments require separate approval.
        </>
      }
    >
      {editing ? (
        <PaymentProviderForm
          ref={form}
          provider="Mercado Pago"
          active={!!accountSuffix}
          disabled={disabled}
          pending={action.isPending ? action.variables : undefined}
          onChange={() => action.reset()}
          onSave={() => action.mutate('save')}
          onTest={() => action.mutate('test')}
          onCancel={() => {
            setEditing(false)
            action.reset()
          }}
        >
          {fields.map(([name, label]) => (
            <CredentialField
              key={name}
              label={label}
              name={name}
              type={
                name === 'access_token' || name === 'webhook_secret'
                  ? 'password'
                  : 'text'
              }
              autoComplete="off"
              required={name !== 'webhook_secret'}
              readOnly={action.isPending}
            />
          ))}
          <Text variant="caption" color="muted">
            Use /v1/integrations/mercadopago/webhook/SELLER_ID on your Polar API
            for order and profile events. Leave the secret blank to keep the
            existing one.
          </Text>
        </PaymentProviderForm>
      ) : (
        <Box gap="s" flexWrap="wrap">
          <Button
            disabled={disabled}
            variant={accountSuffix ? 'secondary' : 'default'}
            onClick={() => {
              action.reset()
              setEditing(true)
            }}
          >
            {accountSuffix ? 'Rotate credentials' : 'Connect Mercado Pago'}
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
              ? `Verified ${action.data.environment} seller ending in ${action.data.account_suffix}.`
              : 'Mercado Pago credentials saved.'
          }
        />
      )}
    </PaymentProviderCard>
  )
}
