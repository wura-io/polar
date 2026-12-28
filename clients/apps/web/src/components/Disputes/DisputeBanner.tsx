'use client'

import { getDisputeReasonExplanation } from '@/utils/dispute'
import { schemas } from '@polar-sh/client'
import { Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
export const DisputeBanner = ({
  dispute,
}: {
  dispute: schemas['Dispute']
  organization: schemas['Organization']
}) => {
  const needsResponse = dispute.status === 'needs_response'
  return (
    <Box
      flexDirection="column"
      borderRadius="l"
      borderWidth={1}
      borderStyle="solid"
      borderColor="border-primary"
      backgroundColor="background-primary"
      overflow="hidden"
    >
      <Box flexDirection="column" rowGap="m" padding="xl">
        <Text variant="heading-xxs" as="h3">
          The customer disputed this payment
        </Text>
        <Text color="muted">{getDisputeReasonExplanation(dispute.reason)}</Text>
        {needsResponse && (
          <Text color="muted">
            Respond directly in your payment provider&apos;s dashboard before
            the deadline.
          </Text>
        )}
      </Box>
    </Box>
  )
}
