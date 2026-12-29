'use client'

import { shouldShowWebhookSignatureNotice } from '@/utils/webhook/signatureNotice'
import { Alert } from '@polar-sh/orbit'

export const WebhookSignatureNotice = ({
  organizationCreatedAt,
}: {
  organizationCreatedAt: string
}) => {
  if (!shouldShowWebhookSignatureNotice(organizationCreatedAt)) {
    return null
  }

  return (
    <Alert
      variant="info"
      title="Webhook signatures"
      description={
        <>
          New endpoints and reset secrets use Standard Webhooks from 8 September
          2026, 00:00 UTC. Check your signature verification before adding an
          endpoint or resetting a secret.
        </>
      }
    />
  )
}
