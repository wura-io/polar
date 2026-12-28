import { schemas } from '@polar-sh/client'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { RefundModal } from './RefundModal'

const mutateAsync = vi.fn().mockResolvedValue({})
vi.mock('@/hooks/queries', () => ({
  useCreateRefund: () => ({ isPending: false, mutateAsync }),
}))

it('locks the Asaas amount and submits the full payment amount', async () => {
  const order = {
    id: 'order-asaas',
    currency: 'brl',
    net_amount: 2990,
    refundable_amount: 2990,
    subscription_id: null,
  } as schemas['Order']
  render(<RefundModal order={order} hide={vi.fn()} />)
  expect(screen.getByRole('textbox')).toBeDisabled()
  expect(
    screen.getByText(/full amount of an Asaas payment/),
  ).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Refund Order' }))
  await waitFor(() =>
    expect(mutateAsync).toHaveBeenCalledWith(
      expect.objectContaining({ order_id: order.id, amount: 2990 }),
    ),
  )
})
