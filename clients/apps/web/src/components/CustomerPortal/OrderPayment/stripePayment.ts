import type { schemas } from '@polar-sh/client'
import type { Stripe, StripeElements } from '@stripe/stripe-js'

export type OrderPaymentSource =
  | { elements: StripeElements }
  | { paymentMethodId: string }
  | null

const EMPTY_BILLING_DETAILS = {
  name: null,
  email: null,
  phone: null,
  address: {
    line1: null,
    line2: null,
    postal_code: null,
    city: null,
    state: null,
    country: null,
  },
}

// The confirmation page is a sibling of the pay page
const getReturnUrl = () => {
  const url = new URL('confirmation', window.location.href)
  url.search = window.location.search
  return url.toString()
}

export const getPayBody = async (
  stripe: Stripe | null,
  source: OrderPaymentSource,
): Promise<schemas['CustomerOrderPay'] | { error: string }> => {
  if (source === null) {
    return {}
  }
  if ('paymentMethodId' in source) {
    return {
      payment_method_id: source.paymentMethodId,
      return_url: getReturnUrl(),
    }
  }
  if (!stripe) {
    return { error: 'The payment form failed to load. Refresh the page.' }
  }
  const { error: submitError } = await source.elements.submit()
  if (submitError) {
    return { error: submitError.message || 'Check your card details.' }
  }
  // Billing details come from the order, so Stripe mustn't collect them
  const { confirmationToken, error } = await stripe.createConfirmationToken({
    elements: source.elements,
    params: {
      payment_method_data: { billing_details: EMPTY_BILLING_DETAILS },
    },
  })
  if (error || !confirmationToken) {
    return { error: error?.message || 'Check your card details.' }
  }
  return {
    payment_processor: 'stripe',
    confirmation_token_id: confirmationToken.id,
    return_url: getReturnUrl(),
  }
}

export const retrieveIntent = async (
  stripe: Stripe,
  clientSecret: string,
): Promise<
  { status: string; lastError?: string } | { error: string | undefined }
> => {
  if (clientSecret.startsWith('seti_')) {
    const { setupIntent, error } =
      await stripe.retrieveSetupIntent(clientSecret)
    return setupIntent
      ? {
          status: setupIntent.status,
          lastError: setupIntent.last_setup_error?.message,
        }
      : { error: error?.message }
  }
  const { paymentIntent, error } =
    await stripe.retrievePaymentIntent(clientSecret)
  return paymentIntent
    ? {
        status: paymentIntent.status,
        lastError: paymentIntent.last_payment_error?.message,
      }
    : { error: error?.message }
}
