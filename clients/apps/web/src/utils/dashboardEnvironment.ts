import { API_VERSION } from '@polar-sh/client'

// The route segment is tab-local. Only the public organization ID goes to the API.
const suffix = '~sandbox'
export const isSandboxRoute = (segment?: string | null) =>
  !!segment?.endsWith(suffix)

export const publicSlug = (segment: string) =>
  isSandboxRoute(segment) ? segment.slice(0, -suffix.length) : segment

export const dashboardSegment = (path: string) =>
  /^\/dashboard\/([^/?#]+)/.exec(path)?.[1]

export function dashboardOrganization<T extends { slug: string | null }>(
  organizations: T[],
  segment?: string,
) {
  if (!segment) return
  const org = organizations.find((item) => item.slug === publicSlug(segment))
  if (org) return { ...org, slug: segment }
}

export function switchEnvironmentPath(path: string) {
  const segment = dashboardSegment(path)
  if (!segment) throw new Error('Select an organization first.')
  const target = isSandboxRoute(segment)
    ? publicSlug(segment)
    : segment + suffix
  const section = path.split(/[?#]/)[0].split('/').slice(3)
  const [area, page] = section
  const keepPage =
    (area === 'products' &&
      [
        'checkout-links',
        'discounts',
        'benefits',
        'meters',
        'custom-fields',
      ].includes(page)) ||
    (area === 'sales' &&
      ['subscriptions', 'checkouts', 'disputes', 'refunds', 'fiscal'].includes(
        page,
      )) ||
    ['analytics', 'settings', 'finance'].includes(area)
  return ['/dashboard', target, ...section.slice(0, keepPage ? 2 : 1)].join('/')
}

export const sandboxHeaders = (id: string) => ({
  'Polar-Version': API_VERSION,
  'Polar-Environment': 'sandbox',
  'Polar-Organization': id,
})

export function dashboardHeaders(): Record<string, string> {
  if (typeof window === 'undefined') return {}
  const segment = dashboardSegment(window.location.pathname)
  const scope = document.querySelector<HTMLElement>(
    '[data-sandbox-organization]',
  )
  if (!isSandboxRoute(segment) && !scope) return {}
  if (
    !scope?.dataset.sandboxOrganization ||
    scope.dataset.segment !== segment
  ) {
    throw new Error('Dashboard environment changed. Reload this page.')
  }
  return sandboxHeaders(scope.dataset.sandboxOrganization)
}
