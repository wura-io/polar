import { Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import Link from 'next/link'

const AuthTermsFooter = () => (
  <Box textAlign="center" marginTop="xl" justifyContent="center">
    <Text color="muted">
      Read the{' '}
      <Link href="/legal/master-services-terms">seller responsibilities</Link>{' '}
      and <Link href="/legal/privacy-policy">privacy policy</Link>.
    </Text>
  </Box>
)

export default AuthTermsFooter
