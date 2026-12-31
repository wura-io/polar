'use client'

import { DashboardBody } from '@/components/Layout/DashboardLayout'
import { dashboardSegment, isSandboxRoute } from '@/utils/dashboardEnvironment'
import { Alert } from '@polar-sh/orbit'
import { usePathname } from 'next/navigation'
import type { PropsWithChildren } from 'react'

const businessSections = new Set([
  'payments',
  'payment-providers',
  'fiscal',
  'subscriptions',
  'disputes',
  'customer-portal',
  'customer-notifications',
  'features',
  'webhooks',
])

export default function SettingsLayout({ children }: PropsWithChildren) {
  const pathname = usePathname()
  const section = pathname.split('/')[4]
  if (
    isSandboxRoute(dashboardSegment(pathname)) &&
    !businessSections.has(section)
  ) {
    return (
      <DashboardBody title="Shared settings">
        <Alert
          variant="info"
          title="These settings apply to both environments"
          description="Exit Sandbox to manage your account, organization identity, members and access credentials."
        />
      </DashboardBody>
    )
  }
  return children
}
