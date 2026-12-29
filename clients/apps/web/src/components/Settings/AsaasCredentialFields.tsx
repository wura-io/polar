import { Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { CredentialField } from './PaymentProviderForm'

export default function AsaasCredentialFields({
  active,
  sandbox,
  pending,
}: {
  active: boolean
  sandbox: boolean
  pending: boolean
}) {
  return (
    <>
      <Box flexDirection="column" gap="s">
        <CredentialField
          label={sandbox ? 'Sandbox API key' : 'Production API key'}
          id="asaas-key"
          name="api_key"
          className="ph-no-capture"
          data-sentry-block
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
        <CredentialField
          label="Webhook token (optional)"
          id="asaas-token"
          name="webhook_secret"
          className="ph-no-capture"
          data-sentry-block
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
