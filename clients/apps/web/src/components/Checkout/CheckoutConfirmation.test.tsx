import { createCheckout } from '@polar-sh/checkout/test-utils'
import { API_VERSION } from '@polar-sh/client'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  createBenefitGrant,
  customBenefit,
  renderConfirmation,
} from '@/test-utils/checkout'

describe('CheckoutConfirmation', () => {
  it('thanks the customer once the checkout has succeeded', () => {
    renderConfirmation()

    expect(screen.getByText('Thank you for your order!')).toBeInTheDocument()
    expect(
      screen.getByText('You now have access to Test Product.'),
    ).toBeInTheDocument()
  })

  it('shows processing until the checkout succeeds, then the success state', async () => {
    const { api } = renderConfirmation({ checkout: { status: 'confirmed' } })

    expect(screen.getByText('We are processing your order')).toBeInTheDocument()

    api.set({ status: 'succeeded' })
    api.emitCheckoutEvent({
      key: 'checkout.updated',
      payload: { status: 'succeeded' },
    })

    expect(
      await screen.findByText('Thank you for your order!'),
    ).toBeInTheDocument()
  })

  it('refetches the checkout with the API version the page was rendered with', async () => {
    const { api } = renderConfirmation({ checkout: { status: 'confirmed' } })

    api.set({ status: 'succeeded' })
    api.emitCheckoutEvent({
      key: 'checkout.updated',
      payload: { status: 'succeeded' },
    })

    await screen.findByText('Thank you for your order!')
    expect(api.requests).toContainEqual(
      expect.objectContaining({
        method: 'GET',
        path: '/v1/checkouts/client/polar_c_test',
        apiVersion: API_VERSION,
      }),
    )
  })

  it('sends the customer back to the checkout when it reopened', async () => {
    const { router, checkout } = renderConfirmation({
      checkout: { status: 'open' },
    })

    await waitFor(() => expect(router.push).toHaveBeenCalledWith(checkout.url))
  })

  it('does not redirect when disabled', async () => {
    const { router } = renderConfirmation({
      checkout: { status: 'open' },
      disabled: true,
    })

    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(router.push).not.toHaveBeenCalled()
  })

  it('explains a failed payment', () => {
    renderConfirmation({ checkout: { status: 'failed' } })

    expect(
      screen.getByText('A problem occurred while processing your order'),
    ).toBeInTheDocument()
  })

  it('keeps the live checkout open until the bank challenge settles', async () => {
    using open = vi.spyOn(window, 'open').mockReturnValue(null)
    const { api } = renderConfirmation({
      checkout: {
        status: 'confirmed',
        payment_processor: 'asaas',
        payment_processor_metadata: {
          environment: 'production',
          intent_next_action_type: 'card_challenge',
        },
      },
    })
    fireEvent.click(
      screen.getByRole('button', { name: /Authenticate with your bank/ }),
    )
    expect(open).toHaveBeenCalledWith(
      expect.stringMatching(/\/card-challenge$/),
      '_blank',
      'noopener,noreferrer',
    )
    expect(screen.queryByText('Thank you for your order!')).toBeNull()
    api.set({
      status: 'succeeded',
      payment_processor_metadata: { environment: 'production' },
    })
    api.emitCheckoutEvent({
      key: 'checkout.updated',
      payload: { status: 'succeeded' },
    })
    expect(
      await screen.findByText('Thank you for your order!'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/Asaas sandbox/)).toBeNull()
  })

  it('directs a pending card challenge to Polar without treating it as success', async () => {
    const { api, router } = renderConfirmation({
      checkout: { status: 'confirmed', payment_processor: 'asaas' },
    })
    api.set({
      payment_processor_metadata: { intent_next_action_type: 'card_challenge' },
    })
    api.emitCheckoutEvent({
      key: 'checkout.updated',
      payload: { status: 'confirmed' },
    })
    await waitFor(() =>
      expect(router.replace).toHaveBeenCalledWith(
        expect.stringMatching(
          /\/v1\/checkouts\/client\/polar_c_test\/card-challenge$/,
        ),
      ),
    )
    expect(
      screen.queryByText('Thank you for your order!'),
    ).not.toBeInTheDocument()
  })

  it('sends the buyer to the paying app when a shared payment token needs authentication', () => {
    renderConfirmation({
      checkout: {
        status: 'confirmed',
        payment_processor_metadata: {
          intent_status: 'requires_action',
          intent_client_secret: 'pi_test_secret',
          intent_next_action_type: 'shared_payment_token_action',
        },
      },
    })

    expect(
      screen.getByText('Complete authentication in the app you used to pay.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Confirm payment')).not.toBeInTheDocument()
  })

  it('lists benefits as they are granted', async () => {
    const { api } = renderConfirmation({
      checkout: {
        product: { ...createCheckout().product, benefits: [customBenefit] },
      },
    })

    expect(await screen.findByText('Granting benefits...')).toBeInTheDocument()

    api.grantBenefits([createBenefitGrant()])
    api.emitCustomerEvent({ key: 'benefit.granted', payload: {} })

    expect(await screen.findByText('Community access')).toBeInTheDocument()
    await waitFor(() =>
      expect(
        screen.queryByText('Granting benefits...'),
      ).not.toBeInTheDocument(),
    )
  })

  it('refreshes the page once the customer session has expired', async () => {
    const { router } = renderConfirmation({
      checkout: {
        product: { ...createCheckout().product, benefits: [customBenefit] },
      },
      customerSessionExpired: true,
    })

    await waitFor(() => expect(router.refresh).toHaveBeenCalledTimes(1))
  })
})
