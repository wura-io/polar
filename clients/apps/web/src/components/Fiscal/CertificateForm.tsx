import { api } from '@/utils/client'
import { dashboardHeaders } from '@/utils/dashboardEnvironment'
import { API_VERSION, unwrap } from '@polar-sh/client'
import { Alert, Button, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation } from '@tanstack/react-query'
import { useRef } from 'react'
import { CredentialField } from '../Settings/PaymentProviderForm'

export function CertificateForm({
  id,
  expires,
  audit,
  refresh,
}: {
  id: string
  expires: string | null
  audit: Record<string, string>[]
  refresh: () => void
}) {
  const form = useRef<HTMLFormElement>(null)
  const mutation = useMutation({
    mutationFn: async (remove: boolean) => {
      if (remove) {
        await unwrap(
          api.DELETE('/v1/organizations/{id}/fiscal/certificate', {
            params: { path: { id } },
          }),
        )
      } else {
        if (!form.current) throw new Error()
        const response = await fetch(
          `${api.baseUrl}/v1/organizations/${id}/fiscal/certificate`,
          {
            method: 'PUT',
            credentials: 'include',
            redirect: 'error',
            cache: 'no-store',
            headers: { 'Polar-Version': API_VERSION, ...dashboardHeaders() },
            body: new FormData(form.current),
          },
        )
        if (!response.ok) throw new Error()
      }
    },
    onSettled: () => form.current?.reset(),
    onSuccess: refresh,
  })
  return (
    <Box
      as="form"
      ref={form}
      flexDirection="column"
      gap="m"
      data-sentry-block
      onSubmit={(e) => {
        e.preventDefault()
        mutation.mutate(false)
      }}
    >
      <Text variant="heading-xs">A1 certificate</Text>
      <details>
        <summary>Recent activity</summary>
        {audit.map(({ at, event, actor }) => (
          <Box key={at}>
            <Text variant="caption">
              {at} / {event} / {actor}
            </Text>
          </Box>
        ))}
      </details>
      {expires && <Text>Expires {expires.slice(0, 10)}</Text>}
      <CredentialField
        label="PKCS#12"
        name="certificate"
        className="ph-no-capture"
        type="file"
        accept=".pfx,.p12"
        required
      />
      <CredentialField
        label="Certificate password"
        name="password"
        className="ph-no-capture"
        type="password"
        autoComplete="new-password"
        required
      />
      {mutation.isError && (
        <Alert
          variant="danger"
          title="Check the issuer, A1, password and certificate trust settings."
        />
      )}
      <Box gap="s">
        <Button type="submit" disabled={mutation.isPending}>
          {expires ? 'Replace A1' : 'Register A1'}
        </Button>
        {expires && (
          <Button
            type="button"
            variant="secondary"
            disabled={mutation.isPending}
            onClick={() => {
              if (
                window.confirm(
                  'Deactivate this certificate? Issuance will be pending.',
                )
              )
                mutation.mutate(true)
            }}
          >
            Deactivate A1
          </Button>
        )}
      </Box>
    </Box>
  )
}
