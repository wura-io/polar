'use client'

import CreateOrganizationForm from '@/components/Organization/CreateOrganizationForm'
import { Section, SectionDescription } from '@/components/Settings/Section'
import { useRouter } from 'next/navigation'

export default function Page() {
  const router = useRouter()

  return (
    <Section>
      <SectionDescription title="New Organization" />
      <CreateOrganizationForm
        onCreated={({ slug }) =>
          router.replace(slug ? `/dashboard/${slug}` : '/dashboard')
        }
      />
    </Section>
  )
}
