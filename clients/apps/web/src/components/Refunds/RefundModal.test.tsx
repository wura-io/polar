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
  expect(screen.getByText(/full amount of this payment/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Refund Order' }))
  await waitFor(() =>
    expect(mutateAsync).toHaveBeenCalledWith(
      expect.objectContaining({ order_id: order.id, amount: 2990 }),
    ),
  )
})

it('accepts a partial Mercado Pago refund within the remaining balance', async () => {
  const order = {
    id: 'order-mercadopago',
    currency: 'brl',
    net_amount: 1001,
    refundable_amount: 800,
    subscription_id: null,
  } as schemas['Order']
  render(<RefundModal order={order} partial hide={vi.fn()} />)
  const input = screen.getByRole('textbox')
  expect(input).toBeEnabled()
  fireEvent.change(input, { target: { value: '2.01' } })
  fireEvent.click(screen.getByRole('button', { name: 'Refund Order' }))
  await waitFor(() =>
    expect(mutateAsync).toHaveBeenCalledWith(
      expect.objectContaining({
        order_id: order.id,
        amount: 201,
        revoke_benefits: false,
        idempotency_key: expect.any(String),
      }),
    ),
  )
})
