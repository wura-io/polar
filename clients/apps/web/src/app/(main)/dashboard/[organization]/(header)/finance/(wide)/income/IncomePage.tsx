import { NetSales } from '@/components/Widgets/NetSales'
import type { schemas } from '@polar-sh/client'
import { Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'

export default function IncomePage({
  organization,
}: {
  organization: schemas['Organization']
}) {
  return (
    <Box
      as="section"
      flexDirection="column"
      gap="xl"
      padding={{ base: 'l', md: '2xl' }}
    >
      <Text as="h1" variant="heading-m">
        Net sales
      </Text>
      <NetSales organizationId={organization.id} />
    </Box>
  )
}
