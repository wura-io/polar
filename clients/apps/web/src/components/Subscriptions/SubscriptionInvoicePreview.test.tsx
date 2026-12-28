import { useSubscriptionChargePreview } from '@/hooks/queries/subscriptions'
import { schemas } from '@polar-sh/client'
import { render } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SubscriptionInvoicePreview, {
  useSubscriptionUpcomingCharge,
} from './SubscriptionInvoicePreview'

vi.mock('@/hooks/queries', () => ({
  useProduct: () => ({
    data: {
      name: 'Starter',
      prices: [
        {
          amount_type: 'fixed',
          price_currency: 'usd',
          price_amount: 1000,
        },
      ],
    },
  }),
}))

vi.mock('@/hooks/queries/subscriptions', () => ({
  useSubscriptionChargePreview: vi.fn(),
}))

vi.mock('@/components/Orders/InvoicePreview', () => ({
  InvoicePreview: ({ totalAmount }: { totalAmount?: number | null }) => (
    <div>
      <span>To be paid {totalAmount}</span>
    </div>
  ),
}))

const subscription = {
  id: 'subscription-1',
  status: 'active',
  cancel_at_period_end: false,
  ended_at: null,
  pause_at_period_end: false,
  resumes_at: null,
  pending_update: null,
  product_id: 'product-1',
  seats: null,
  prices: [{ amount_type: 'fixed', price_amount: 1000, price_currency: 'usd' }],
  meters: [],
  currency: 'usd',
  product: { name: 'Starter' },
  current_period_end: '2026-10-27T00:00:00Z',
} as unknown as schemas['Subscription']

const chargePreview: schemas['SubscriptionChargePreview'] = {
  base_amount: 1000,
  metered_amount: 0,
  proration_amount: 0,
  prorations: [],
  subtotal_amount: 1000,
  discount_amount: 0,
  net_amount: 1000,
  total_amount: 1000,
  due_amount: 1000,
}

const UpcomingCharge = ({
  subscription,
}: {
  subscription: schemas['Subscription']
}) => {
  const charge = useSubscriptionUpcomingCharge(subscription)
  return charge ? (
    <>
      {charge.title}
      <SubscriptionInvoicePreview subscription={subscription} charge={charge} />
    </>
  ) : null
}

describe('SubscriptionInvoicePreview', () => {
  beforeEach(() => {
    vi.mocked(useSubscriptionChargePreview).mockReturnValue({
      data: chargePreview,
    } as unknown as ReturnType<typeof useSubscriptionChargePreview>)
  })

  it('passes the renewal total through to the invoice preview', () => {
    const { container } = render(<UpcomingCharge subscription={subscription} />)

    expect(container.textContent).toContain('Upcoming renewal')
    expect(container.textContent).toContain('To be paid 1000')
  })

  it('hides the final charge when usage is billed on its own meter cycle', () => {
    const { container } = render(
      <UpcomingCharge
        subscription={
          {
            ...subscription,
            cancel_at_period_end: true,
            current_meter_period_end: '2026-10-01T00:00:00Z',
            meters: [
              {
                id: 'meter-1',
                amount: 1840,
                meter: { id: 'meter', name: 'API requests' },
              },
            ],
          } as unknown as schemas['Subscription']
        }
      />,
    )

    expect(container.textContent).toBe('')
  })

  it('keeps the renewal of a free plan with a scheduled paid plan', () => {
    const { container } = render(
      <UpcomingCharge
        subscription={
          {
            ...subscription,
            prices: [
              { amount_type: 'fixed', price_amount: 0, price_currency: 'usd' },
            ],
            current_meter_period_end: '2026-10-01T00:00:00Z',
            meters: [
              {
                id: 'meter-1',
                amount: 1840,
                meter: { id: 'meter', name: 'API requests' },
              },
            ],
          } as unknown as schemas['Subscription']
        }
      />,
    )

    expect(container.textContent).toContain('Upcoming renewal')
  })
})
