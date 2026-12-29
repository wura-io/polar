'use client'

import { DashboardBody } from '@/components/Layout/DashboardLayout'
import { useModal } from '@/components/Modal/useModal'
import NewWebhookModal from '@/components/Settings/Webhook/NewWebhookModal'
import WebhookSettings from '@/components/Settings/Webhook/WebhookSettings'
import { schemas } from '@polar-sh/client'
import { Button } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'

export default function ClientPage({
  organization: org,
}: {
  organization: schemas['Organization']
}) {
  const { isShown, show, hide } = useModal()

  return (
    <DashboardBody
      wrapperClassName="max-w-(--breakpoint-md)!"
      title="Webhooks"
      header={
        <Box alignItems="center" columnGap="s">
          <Button onClick={show}>Add Endpoint</Button>
        </Box>
      }
    >
      <WebhookSettings org={org} />
      <NewWebhookModal
        key={org.id}
        isShown={isShown}
        hide={hide}
        organization={org}
      />
    </DashboardBody>
  )
}
