import { afterEach, expect, it } from 'vitest'
import { getQueryClient } from './api/query'
import { dashboardHeaders, switchEnvironmentPath } from './dashboardEnvironment'

afterEach(() => {
  document.querySelector('[data-sandbox-organization]')?.remove()
  history.replaceState(null, '', '/')
})

it('keeps a late sandbox response out of the production cache', async () => {
  const production = getQueryClient('/dashboard/demo/products')
  const sandbox = getQueryClient('/dashboard/demo~sandbox/products')
  const queryKey = ['products', 'principal']
  const pending = sandbox.fetchQuery({
    queryKey,
    queryFn: async () => ['test'],
  })
  production.setQueryData(queryKey, ['live'])
  await pending
  expect(
    getQueryClient('/dashboard/demo~sandbox').getQueryData(queryKey),
  ).toEqual(['test'])
  expect(production.getQueryData(queryKey)).toEqual(['live'])
  sandbox.clear()
  production.clear()
})

it.each([
  ['/dashboard/demo/products/abc/edit', '/dashboard/demo~sandbox/products'],
  ['/dashboard/demo/customers/123', '/dashboard/demo~sandbox/customers'],
  [
    '/dashboard/demo~sandbox/sales/subscriptions?customer=123',
    '/dashboard/demo/sales/subscriptions',
  ],
  [
    '/dashboard/demo/settings/payment-providers',
    '/dashboard/demo~sandbox/settings/payment-providers',
  ],
  [
    '/dashboard/demo~sandbox/settings/webhooks/endpoints/id',
    '/dashboard/demo/settings/webhooks',
  ],
])(
  'changes environment without carrying resource IDs from %s',
  (path, target) => {
    expect(switchEnvironmentPath(path)).toBe(target)
  },
)

it('requires the server-resolved principal and never reuses it on another route', () => {
  history.replaceState(null, '', '/dashboard/demo~sandbox/products')
  expect(() => dashboardHeaders()).toThrow()
  const scope = document.createElement('section')
  scope.dataset.sandboxOrganization = 'principal'
  scope.dataset.segment = 'demo~sandbox'
  document.body.append(scope)
  const request = dashboardHeaders()
  history.replaceState(null, '', '/dashboard/other/products')
  expect(() => dashboardHeaders()).toThrow()
  scope.remove()
  expect(dashboardHeaders()).toEqual({})
  expect(request).toMatchObject({
    'Polar-Environment': 'sandbox',
    'Polar-Organization': 'principal',
  })
})
