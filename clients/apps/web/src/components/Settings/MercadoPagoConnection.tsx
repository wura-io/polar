'use client'

import { extractApiErrorMessage } from '@/utils/api/errors'
import { api } from '@/utils/client'
import { Alert, Button, Input, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'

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
    mutationFn: async (test: boolean) => {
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
      const result = test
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
    onSuccess: (data, test) => {
      if (!test) {
        queryClient.setQueryData(['payment-providers', organizationId], data)
        setEditing(false)
      }
    },
  })
  return (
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
          Mercado Pago
        </Text>
        <Text variant="caption">
          {sandbox ? 'Sandbox' : 'Production'}
          {accountSuffix && ' / Default for BRL'}
        </Text>
      </Box>
      <Text color="muted" variant="caption">
        {accountSuffix && `Seller ending in ${accountSuffix}. `}
        {sandbox
          ? 'Use the credentials under Test for a Brazilian seller.'
          : 'Use production credentials for an approved Brazilian seller. Saving enables real card charges.'}{' '}
        Automatic payments require separate approval.
      </Text>
      {editing ? (
        <Box
          as="form"
          ref={form}
          flexDirection="column"
          gap="m"
          onChange={() => action.reset()}
          onSubmit={(event) => {
            event.preventDefault()
            action.mutate(false)
          }}
        >
          {fields.map(([name, label]) => (
            <Box
              key={name}
              as="label"
              display="flex"
              flexDirection="column"
              gap="s"
            >
              <Text variant="caption">{label}</Text>
              <Input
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
            </Box>
          ))}
          <Text variant="caption" color="muted">
            Use /v1/integrations/mercadopago/webhook/SELLER_ID on your Polar API
            for order and profile events. Leave the secret blank to keep the
            existing one.
          </Text>
          <Box flexWrap="wrap" gap="s">
            <Button type="submit" disabled={disabled || action.isPending}>
              {accountSuffix ? 'Save credentials' : 'Use Mercado Pago for BRL'}
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={action.isPending}
              onClick={() => {
                if (form.current?.reportValidity()) action.mutate(true)
              }}
            >
              Test connection
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={action.isPending}
              onClick={() => {
                setEditing(false)
                action.reset()
              }}
            >
              Cancel
            </Button>
          </Box>
        </Box>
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
            action.variables
              ? `Verified ${action.data.environment} seller ending in ${action.data.account_suffix}.`
              : 'Mercado Pago credentials saved.'
          }
        />
      )}
    </Box>
  )
}
