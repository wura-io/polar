'use client'

import { switchEnvironmentPath } from '@/utils/dashboardEnvironment'
import { Button, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { FlaskConical } from '@polar-sh/orbit/icons'

export const switchEnvironment = () =>
  window.location.assign(switchEnvironmentPath(window.location.pathname))

const SandboxBanner = ({ checkout = false }: { checkout?: boolean }) => (
  <Box
    role="status"
    position="sticky"
    top={0}
    zIndex={30}
    flexShrink={0}
    gap="m"
    alignItems="center"
    justifyContent="center"
    backgroundColor="background-warning"
    borderBottomWidth={1}
    borderStyle="solid"
    borderColor="border-warning"
    px="l"
    py="s"
  >
    <Box flexShrink={0} color="text-warning">
      <FlaskConical size={18} />
    </Box>
    <Text variant="body">
      <strong>Sandbox</strong> &mdash;{' '}
      {checkout
        ? 'Test checkout. No real payment will be taken.'
        : "You're viewing and editing test data."}
    </Text>
    {!checkout && (
      <Box flexShrink={0}>
        <Button size="sm" variant="secondary" onClick={switchEnvironment}>
          Exit Sandbox
        </Button>
      </Box>
    )}
  </Box>
)

export default SandboxBanner
