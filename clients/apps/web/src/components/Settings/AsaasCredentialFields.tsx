import { Input, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'

export default function AsaasCredentialFields({
  active,
  pending,
}: {
  active: boolean
  pending: boolean
}) {
  return (
    <>
      <Box flexDirection="column" gap="s">
        <Box as="label" htmlFor="asaas-key">
          <Text variant="caption">Sandbox API key</Text>
        </Box>
        <Input
          id="asaas-key"
          name="api_key"
          type="password"
          autoComplete="new-password"
          required
          readOnly={pending}
        />
        {active && (
          <Text variant="caption" color="muted">
            Use a new key from the same account.
          </Text>
        )}
      </Box>
      <Box flexDirection="column" gap="s">
        <Box as="label" htmlFor="asaas-token">
          <Text variant="caption">Webhook token (optional)</Text>
        </Box>
        <Input
          id="asaas-token"
          name="webhook_secret"
          type="password"
          autoComplete="new-password"
          minLength={32}
          maxLength={255}
          readOnly={pending}
        />
        <Text variant="caption" color="muted">
          Use the same token in Asaas for /v1/integrations/asaas/webhook on your
          Polar API. Leave blank to keep the existing token. If you skipped this
          step, set a new token before enabling delivery.
        </Text>
      </Box>
    </>
  )
}
