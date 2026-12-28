'use client'

import { extractApiErrorMessage } from '@/utils/api/errors'
import { api } from '@/utils/client'
import { unwrap } from '@polar-sh/client'
import { Alert, Button, Input, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'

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
  const renewals = useRef<HTMLInputElement>(null)
  const [editing, setEditing] = useState(false)
  const queryClient = useQueryClient()
  const queryKey = ['payment-providers', organizationId]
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
            off_session: renewals.current?.checked ?? false,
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
          AbacatePay
        </Text>
        <Text variant="caption">
          {sandbox ? 'Sandbox' : 'Production'}
          {active && ' / Default for BRL'}
        </Text>
      </Box>
      <Text color="muted" variant="caption">
        {active && settings.data
          ? `Store ending in ${settings.data.account_suffix}. ${settings.data.off_session ? 'Monthly and yearly card renewals enabled.' : 'One-time card payments only.'}`
          : sandbox
            ? 'Accept BRL card payments directly in your test store. No real money will move.'
            : 'Receive BRL card payments directly in your AbacatePay store.'}
      </Text>
      {active && settings.isError && (
        <Alert
          variant="danger"
          title="Could not load the connected store"
          actions={[{ text: 'Retry', onClick: () => void settings.refetch() }]}
        />
      )}
      {active && settings.data?.webhook_url && (
        <Box flexDirection="column" gap="s">
          <Text variant="caption">
            Send transparent card events to this URL using the same webhook
            secret.
          </Text>
          <Input
            aria-label="Webhook URL"
            readOnly
            value={settings.data.webhook_url}
            onFocus={(e) => e.target.select()}
          />
        </Box>
      )}
      {editing ? (
        <Box
          as="form"
          ref={form}
          flexDirection="column"
          gap="m"
          onChange={() => action.reset()}
          onSubmit={(event) => {
            event.preventDefault()
            action.mutate('save')
          }}
        >
          {sandbox ? (
            <Text variant="caption">
              Use both keys from the same test store with transparent card
              payments enabled.
            </Text>
          ) : (
            <Alert
              variant="warning"
              title="Production payments"
              description="Saving enables real charges. Use both live keys from the same store with transparent card payments enabled."
            />
          )}
          <Box as="label" display="flex" flexDirection="column" gap="s">
            {sandbox ? 'Sandbox API key' : 'Production API key'}
            <Input
              name="api_key"
              type="password"
              autoComplete="new-password"
              required
              readOnly={busy}
            />
          </Box>
          <Box as="label" display="flex" flexDirection="column" gap="s">
            Public key
            <Input
              name="public_key"
              autoComplete="off"
              required
              readOnly={busy}
            />
          </Box>
          <Box as="label" display="flex" flexDirection="column" gap="s">
            Webhook secret (32 to 255 characters)
            <Input
              name="webhook_secret"
              type="password"
              autoComplete="new-password"
              minLength={32}
              maxLength={255}
              required
              readOnly={busy}
            />
          </Box>
          <Box as="label">
            <input
              ref={renewals}
              type="checkbox"
              disabled={busy}
              defaultChecked={active && settings.data?.off_session}
            />{' '}
            {sandbox
              ? "Enable test renewals with the buyer's saved card"
              : 'AbacatePay has authorized this store to charge saved cards for automatic renewals. Enable renewals with buyer consent.'}
          </Box>
          <Box flexWrap="wrap" gap="s">
            <Button
              type="submit"
              disabled={busy}
              loading={action.isPending && action.variables === 'save'}
            >
              {active
                ? 'Save credentials'
                : sandbox
                  ? 'Use AbacatePay for BRL'
                  : 'Enable live BRL payments'}
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={busy}
              onClick={() => {
                if (form.current?.reportValidity()) action.mutate('test')
              }}
            >
              Test API key
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={action.isPending}
              onClick={() => {
                action.reset()
                setEditing(false)
              }}
            >
              Cancel
            </Button>
          </Box>
        </Box>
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
      {action.isSuccess && action.variables === 'test' && (
        <Alert
          variant="success"
          title={`API access verified for store ending in ${action.data.account_suffix}.`}
        />
      )}
    </Box>
  )
}
