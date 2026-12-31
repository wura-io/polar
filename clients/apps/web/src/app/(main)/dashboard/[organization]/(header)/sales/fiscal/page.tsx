import { Invoices } from '@/components/Fiscal/Invoices'
import { DashboardBody } from '@/components/Layout/DashboardLayout'
import { getOrganizationBySlugOrNotFound } from '@/utils/organization'

export default async function Page({
  params,
}: {
  params: Promise<{ organization: string }>
}) {
  const organization = await getOrganizationBySlugOrNotFound(
    (await params).organization,
  )
  return (
    <DashboardBody title="Notas fiscais">
      <Invoices key={organization.slug} organization={organization} />
    </DashboardBody>
  )
}
