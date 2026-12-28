import { useOrganizationPaymentStatus } from '@/hooks/queries'
import { CONFIG } from '@/utils/config'
import { schemas } from '@polar-sh/client'
import { Alert } from '@polar-sh/orbit'

interface OrganizationStatusBannerProps {
  organization: schemas['Organization']
}

export const OrganizationStatusBanner = ({
  organization,
}: OrganizationStatusBannerProps) => {
  const { data: paymentStatus, isLoading } = useOrganizationPaymentStatus(
    organization.id,
  )

  if (isLoading || CONFIG.IS_SANDBOX) {
    return null
  }

  if (
    paymentStatus &&
    ['denied', 'offboarding', 'offboarded', 'blocked'].includes(
      paymentStatus.organization_status,
    )
  ) {
    return (
      <Alert
        variant="warning"
        title="This organization has restricted access."
      />
    )
  }
  return null
}
