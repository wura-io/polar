import { renderWithProviders } from '@/test-utils/render'
import { API_URL, server } from '@/test-utils/server'
import { fireEvent, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import AbacatePaySettings from './AbacatePaySettings'

it('tests credentials without saving and submits renewals only when selected', async () => {
  const endpoint = `${API_URL}/v1/organizations/org/payment-providers/abacatepay`
  const store = { account_suffix: '123456', webhook_url: null }
  const saves: unknown[] = []
  server.use(
    http.post(`${endpoint}/test`, () => HttpResponse.json(store)),
    http.put(endpoint, async ({ request }) => {
      saves.push(await request.json())
      return HttpResponse.json(store)
    }),
  )
  renderWithProviders(
    <AbacatePaySettings
      organizationId="org"
      active={false}
      sandbox={false}
      disabled={false}
    />,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Connect AbacatePay' }))
  const form = within(
    screen.getByRole('form', { name: 'AbacatePay credentials' }),
  )
  fireEvent.change(form.getByLabelText('Production API key'), {
    target: { value: 'test-key' },
  })
  fireEvent.change(form.getByLabelText('Public key'), {
    target: { value: 'public-key' },
  })
  fireEvent.change(form.getByLabelText('Webhook secret'), {
    target: { value: 'x'.repeat(32) },
  })
  const renewals = form.getByRole('checkbox', { name: /automatic renewals/ })
  expect(renewals).not.toBeChecked()
  fireEvent.click(form.getByRole('button', { name: 'Test connection' }))
  expect(await screen.findByText(/API access verified/)).toBeVisible()
  expect(saves).toHaveLength(0)

  fireEvent.click(renewals)
  fireEvent.click(form.getByRole('button', { name: 'Use AbacatePay for BRL' }))
  expect(await screen.findByText('AbacatePay credentials saved.')).toBeVisible()
  expect(saves).toEqual([expect.objectContaining({ off_session: true })])
})
