import SandboxBanner from '@/components/Sandbox/SandboxBanner'
import { AuthProvider } from '@/providers/auth'
import { getServerSideAPI } from '@/utils/client/serverside'
import { isSandboxRoute, publicSlug } from '@/utils/dashboardEnvironment'
import { getOrganizationBySlug } from '@/utils/organization'
import { getAuthenticatedUser } from '@/utils/user'
import { Alert } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { Metadata } from 'next'
import { notFound, redirect } from 'next/navigation'

export async function generateMetadata(props: {
  params: Promise<{ organization: string }>
}): Promise<Metadata> {
  const params = await props.params
  // Non-throwing: access is enforced in the layout, so metadata must not 404 a
  // member who needs to re-authenticate through SSO.
  const organization = await getOrganizationBySlug(params.organization)
  if (!organization) {
    return { title: 'Polar' }
  }
  return {
    title: {
      template: `%s | ${organization.display_name} | Polar`,
      default: organization.display_name,
    },
  }
}

export default async function Layout(props: {
  params: Promise<{ organization: string }>
  children: React.ReactNode
}) {
  const params = await props.params
  const { children } = props
  const slug = publicSlug(params.organization)

  const user = await getAuthenticatedUser()
  const memberOrganizations = user?.member_organizations ?? []

  const organization = user?.organizations?.find(
    (org) => org.platform_id === null && org.slug === slug,
  )
  if (!organization) {
    // Not accessible in this session. A member of an org that enforces SSO must
    // re-authenticate through SSO; a non-member gets a 404 (no leak).
    const membership = memberOrganizations.find(
      (org) => org.platform_id === null && org.slug === slug,
    )
    if (membership?.requires_sso) {
      redirect(`/auth/sso/${slug}`)
    }
    if (!membership) {
      notFound()
    }
    redirect('/dashboard')
  }

  if (!isSandboxRoute(params.organization)) return children

  const api = await getServerSideAPI()
  const { data } = await api.GET('/v1/organizations/{id}/environment', {
    params: { path: { id: organization.id } },
    cache: 'no-store',
  })
  const scoped =
    data === 'sandbox'
      ? await getOrganizationBySlug(params.organization)
      : undefined
  if (!user || !scoped) {
    return (
      <Box flexDirection="column" gap="l">
        <SandboxBanner />
        <Alert
          variant="danger"
          title="Sandbox is unavailable"
          description="No production data has been loaded."
        />
      </Box>
    )
  }
  return (
    <Box
      data-sandbox-organization={organization.id}
      data-segment={params.organization}
      flexDirection="column"
      flexGrow={1}
      minHeight={0}
    >
      <SandboxBanner />
      <AuthProvider
        value={{
          ...user,
          organizations: user.organizations?.map((org) =>
            org.id === scoped.id ? { ...scoped, slug } : org,
          ),
        }}
      >
        {children}
      </AuthProvider>
    </Box>
  )
}
