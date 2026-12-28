import { getOrganizationBySlugOrNotFound } from '@/utils/organization'
import { Metadata } from 'next'
import IncomePage from './IncomePage'

export async function generateMetadata(): Promise<Metadata> {
  return {
    title: 'Net sales',
  }
}

export default async function Page(props: {
  params: Promise<{ organization: string }>
}) {
  const params = await props.params
  const organization = await getOrganizationBySlugOrNotFound(
    params.organization,
  )

  return <IncomePage organization={organization} />
}
