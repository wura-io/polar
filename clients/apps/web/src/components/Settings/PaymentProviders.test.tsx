import { renderWithProviders } from '@/test-utils/render'
import { API_URL, server } from '@/test-utils/server'
import type { schemas } from '@polar-sh/client'
import { fireEvent, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import PaymentProviders from './PaymentProviders'

it('verifies Production Asaas credentials without saving or caching them', async () => {
  const endpoint = `${API_URL}/v1/organizations/org/payment-providers/`
  const account = {
    processor: 'asaas',
    environment: 'production',
    account_suffix: '123456',
  }
  const key = '$aact_prod_fake'
  const secret = 'fake-webhook-secret'.repeat(2)
  const saves: unknown[] = []
  server.use(
    http.get(endpoint, () =>
      HttpResponse.json({
        environment: 'production',
        processor: null,
        account_suffix: null,
        connections: [],
      }),
    ),
    http.post(`${endpoint}asaas/test`, async ({ request }) => {
      expect(await request.json()).toEqual({ api_key: key })
      return HttpResponse.json(account)
    }),
    http.put(endpoint, async ({ request }) => {
      saves.push(await request.json())
      return HttpResponse.json(account)
    }),
  )
  const { queryClient, posthog } = renderWithProviders(
    <PaymentProviders
      organization={
        { id: 'org', name: 'Store', slug: 'store' } as schemas['Organization']
      }
    />,
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Connect Asaas' }))
  const form = within(screen.getByRole('form', { name: 'Asaas credentials' }))
  fireEvent.change(form.getByLabelText('Production API key'), {
    target: { value: key },
  })
  fireEvent.change(form.getByLabelText(/Webhook token/), {
    target: { value: secret },
  })
  fireEvent.click(form.getByRole('button', { name: 'Test connection' }))
  expect(await screen.findByText(/No payment was made/)).toBeVisible()
  expect(saves).toHaveLength(0)
  fireEvent.click(form.getByRole('button', { name: 'Connect Asaas' }))
  expect(await screen.findByText('Asaas credentials saved.')).toBeVisible()
  expect(saves).toEqual([
    { processor: 'asaas', api_key: key, webhook_secret: secret },
  ])
  const recorded = JSON.stringify([
    ...queryClient
      .getMutationCache()
      .getAll()
      .map((m) => m.state),
    ...queryClient
      .getQueryCache()
      .getAll()
      .map((q) => q.state),
    ...posthog.events,
  ])
  expect(recorded).not.toContain(key)
  expect(recorded).not.toContain(secret)
})
