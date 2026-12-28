import { useDashboardOrganization } from '@/hooks/dashboardOrganization'
import { NetSales } from './NetSales'
import { WidgetContainer } from './WidgetContainer'
import { WidgetGuard } from './WidgetGuard'
import { WidgetLink } from './WidgetLink'

export interface AccountWidgetProps {
  className?: string
}

export const AccountWidget = ({ className }: AccountWidgetProps) => {
  const org = useDashboardOrganization()
  return (
    <WidgetGuard
      permission="sales:read"
      title="Net sales"
      className={className}
    >
      <WidgetContainer
        title="Net sales"
        className={className}
        action={<WidgetLink href={`/dashboard/${org.slug}/finance/income`} />}
      >
        <NetSales organizationId={org.id} compact />
      </WidgetContainer>
    </WidgetGuard>
  )
}
