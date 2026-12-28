import {
  Footer,
  Intro,
  Text,
  WrapperPolar,
} from '../components/foundation'
import type { schemas } from '../types'

export function OrganizationOffboarded({
  email,
  organization_name,
}: schemas['OrganizationOffboardedProps']) {
  return (
    <WrapperPolar
      preview={`${organization_name} has been offboarded from Polar`}
    >
      <Intro headline={`${organization_name} has been offboarded`}>
        Your organization{' '}
        <Text as="span" weight="bold">
          {organization_name}
        </Text>{' '}
        has been offboarded from Polar. New payments, including checkouts and
        subscription renewals, are now disabled.
      </Intro>
      <Text>
        Check your payment provider account for settlements and bank statements.
      </Text>
      <Text>
        If you have any questions, just reply to this email and our team will
        help.
      </Text>
      <Footer email={email} />
    </WrapperPolar>
  )
}

OrganizationOffboarded.PreviewProps = {
  email: 'admin@example.com',
  organization_name: 'Acme Inc.',
}

export default OrganizationOffboarded
