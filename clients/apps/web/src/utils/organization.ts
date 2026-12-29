import { notFound } from 'next/navigation'
import { cache } from 'react'
import { getServerSideAPI } from '@/utils/client/serverside'
import {
  dashboardOrganization,
  isSandboxRoute,
} from '@/utils/dashboardEnvironment'
import { getUserOrganizations } from '@/utils/user'

export const getOrganizationBySlug = cache(async (slug: string) => {
  const organizations = await getUserOrganizations()
  const principal = dashboardOrganization(organizations, slug)
  if (!principal || !isSandboxRoute(slug)) return principal
  const api = await getServerSideAPI()
  const { data } = await api.GET('/v1/organizations/{id}', {
    params: { path: { id: principal.id } },
    cache: 'no-store',
  })
  if (!data) return
  return { ...principal, ...data, slug }
})

export const getOrganizationBySlugOrNotFound = async (slug: string) =>
  (await getOrganizationBySlug(slug)) ?? notFound()
