import { Client } from '@polar-sh/client'
import { cookies, headers } from 'next/headers'
import { notFound } from 'next/navigation'
import { cache } from 'react'
import {
  dashboardOrganization,
  dashboardSegment,
  isSandboxRoute,
  sandboxHeaders,
} from '../dashboardEnvironment'
import { POLAR_REQUEST_PATH_HEADER } from '../login'
import { getUserOrganizations } from '../user'
import { createServerSideAPI } from '.'

const _getServerSideAPI = async (token?: string): Promise<Client> => {
  const requestHeaders = await headers()
  const segment = dashboardSegment(
    requestHeaders.get(POLAR_REQUEST_PATH_HEADER) ?? '',
  )
  if (!token && segment && isSandboxRoute(segment)) {
    const organization = dashboardOrganization(
      await getUserOrganizations(),
      segment,
    )
    if (!organization) notFound()
    return createServerSideAPI(
      requestHeaders,
      await cookies(),
      undefined,
      sandboxHeaders(organization.id),
    )
  }
  return createServerSideAPI(requestHeaders, await cookies(), token)
}

// Memoize the API instance for the duration of the request
export const getServerSideAPI = cache(_getServerSideAPI)
