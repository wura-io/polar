import {
  createPolarCore,
  webhooks as sdkWebhooks,
} from '@wura-io/polar-sdk/2026-10'
import { describe, expect, it, vi } from 'vitest'
import { webhooks } from '../plugins/webhooks'
import { createMockCustomer } from './utils/mocks'

vi.mock('@wura-io/polar-sdk/2026-10', async (importOriginal) => {
  const original =
    await importOriginal<typeof import('@wura-io/polar-sdk/2026-10')>()
  return {
    ...original,
    webhooks: { ...original.webhooks, validateEvent: vi.fn() },
  }
})

vi.mock('better-auth/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('better-auth/api')>()),
  createAuthEndpoint: (_path: string, _options: unknown, handler: unknown) =>
    handler,
}))

describe('fork webhook dispatch', () => {
  it('passes the verified fork customer payload to the matching handler', async () => {
    const event: sdkWebhooks.WebhookCustomerCreatedPayload = {
      type: 'customer.created',
      timestamp: new Date().toISOString(),
      api_version: '2026-10',
      data: createMockCustomer(),
    }
    vi.mocked(sdkWebhooks.validateEvent).mockResolvedValue(event)
    const onCustomerCreated = vi.fn()
    const endpoint = webhooks({ secret: 'test', onCustomerCreated })(
      createPolarCore({ accessToken: 'test' }),
    ).polarWebhooks

    await endpoint({
      request: new Request('https://example.com/api/auth/polar/webhooks', {
        method: 'POST',
        body: '{}',
      }),
      context: { logger: { error: vi.fn() } },
      json: (value: unknown) => value,
    } as never)

    expect(onCustomerCreated).toHaveBeenCalledWith(event)
  })
})
