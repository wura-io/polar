import { useCustomerOrderPay } from '@/hooks/queries/customerPortal'
import { extractApiErrorMessage } from '@/utils/api/errors'
import { type Client, type schemas } from '@polar-sh/client'
import type { Stripe } from '@stripe/stripe-js'
import { useEffect, useRef, useState } from 'react'

import {
  getPayBody,
  retrieveIntent,
  type OrderPaymentSource,
} from './stripePayment'
export type { OrderPaymentSource } from './stripePayment'

export const POLL_INTERVAL_MS = 2000
export const MAX_POLL_ATTEMPTS = 60

const PAYMENT_FAILED = 'Your payment failed. Try again or use another card.'
const PAYMENT_NOT_COMPLETED = "Your payment wasn't completed. Try again."

export type OrderPaymentState =
  | { status: 'idle' }
  | { status: 'paying' }
  | { status: 'confirming' }
  | { status: 'challenge' }
  | { status: 'succeeded' }
  // Still not settled after polling: it may yet succeed, so it isn't a failure
  | { status: 'unconfirmed' }
  | { status: 'failed'; error: string }

// The intent can't succeed without a new payment method, so no webhook will mark
// the order as paid. A pending order stays pending, so polling can't tell.
const FAILED_INTENT_STATUSES = ['requires_payment_method', 'canceled']

export const getRedirectClientSecret = (search: URLSearchParams) =>
  search.get('payment_intent_client_secret') ??
  search.get('setup_intent_client_secret')

const getConfirmedState = async (
  api: Client,
  orderId: string,
): Promise<OrderPaymentState | null> => {
  const { data: order } = await api.GET('/v1/customer-portal/orders/{id}', {
    params: { path: { id: orderId } },
  })
  if (order?.status === 'paid') {
    return { status: 'succeeded' }
  }
  if (
    order?.payment_processor_metadata?.processor === 'asaas' &&
    order.payment_processor_metadata.intent_next_action_type ===
      'card_challenge'
  ) {
    return { status: 'challenge' }
  }
  if (
    (order?.payment_processor_metadata?.processor === 'asaas' ||
      order?.payment_processor_metadata?.processor === 'mercadopago' ||
      order?.payment_processor_metadata?.processor === 'abacatepay') &&
    order.payment_processor_metadata.intent_status === 'requires_payment_method'
  ) {
    return { status: 'failed', error: PAYMENT_FAILED }
  }
  if (order?.status === 'draft') {
    return { status: 'failed', error: PAYMENT_FAILED }
  }
  return null
}

export const useOrderPayment = ({
  api,
  orderId,
  onSucceeded,
  processing = false,
}: {
  api: Client
  orderId: string
  onSucceeded: () => void
  processing?: boolean
}) => {
  const payOrder = useCustomerOrderPay(api)
  const [state, setState] = useState<OrderPaymentState>(
    processing ? { status: 'confirming' } : { status: 'idle' },
  )
  const onSucceededRef = useRef(onSucceeded)
  const redirectConfirmedRef = useRef(false)

  useEffect(() => {
    onSucceededRef.current = onSucceeded
  })

  useEffect(() => {
    if (state.status !== 'confirming') {
      return
    }
    let attempts = 0
    const interval = setInterval(async () => {
      attempts++
      const confirmed = await getConfirmedState(api, orderId).catch(() => null)
      if (confirmed) {
        clearInterval(interval)
        setState(confirmed)
        if (confirmed.status === 'succeeded') {
          onSucceededRef.current()
        }
      } else if (attempts >= MAX_POLL_ATTEMPTS) {
        clearInterval(interval)
        setState({ status: 'unconfirmed' })
      }
    }, POLL_INTERVAL_MS)
    return () => clearInterval(interval)
  }, [state.status, api, orderId])

  const fail = (error: string) => setState({ status: 'failed', error })

  const pay = async (stripe: Stripe | null, source: OrderPaymentSource) => {
    setState({ status: 'paying' })

    const body = await getPayBody(stripe, source)
    if ('error' in body) {
      fail(body.error)
      return
    }

    try {
      const { data: order, error } = await payOrder.mutateAsync({
        id: orderId,
        body,
      })
      if (error || !order) {
        fail(extractApiErrorMessage(error ?? {}, PAYMENT_FAILED))
        return
      }

      const metadata = order.payment_processor_metadata
      if (FAILED_INTENT_STATUSES.includes(metadata.intent_status)) {
        fail(PAYMENT_FAILED)
        return
      }
      if (metadata.intent_status === 'requires_action') {
        if (!stripe || !metadata.intent_client_secret) {
          fail('Your card needs to be authenticated. Refresh and try again.')
          return
        }
        const result = await stripe.handleNextAction({
          clientSecret: metadata.intent_client_secret,
        })
        if (result.error) {
          fail(result.error.message || PAYMENT_FAILED)
          return
        }
        const intentError = result.paymentIntent
          ? result.paymentIntent.last_payment_error
          : result.setupIntent?.last_setup_error
        const intentStatus = (result.paymentIntent ?? result.setupIntent)
          ?.status
        if (intentStatus && FAILED_INTENT_STATUSES.includes(intentStatus)) {
          fail(intentError?.message || PAYMENT_FAILED)
          return
        }
        // Dismissed, e.g. a closed 3DS pop-up or QR code. The next attempt cancels it.
        if (intentStatus === 'requires_action') {
          fail(PAYMENT_NOT_COMPLETED)
          return
        }
      }
      setState({ status: 'confirming' })
    } catch {
      fail('Network error. Check your connection and try again.')
    }
  }

  const confirmRedirect = async (
    stripe: Stripe | null,
    clientSecret: string,
  ) => {
    if (redirectConfirmedRef.current) {
      return
    }
    redirectConfirmedRef.current = true
    if (!stripe) {
      fail("We couldn't check your payment. Refresh the page.")
      return
    }
    setState({ status: 'paying' })

    try {
      const intent = await retrieveIntent(stripe, clientSecret)
      if ('error' in intent) {
        fail(intent.error || PAYMENT_FAILED)
        return
      }
      if (FAILED_INTENT_STATUSES.includes(intent.status)) {
        fail(intent.lastError || PAYMENT_FAILED)
        return
      }
      if (intent.status === 'requires_action') {
        fail(PAYMENT_NOT_COMPLETED)
        return
      }
      setState({ status: 'confirming' })
    } catch {
      fail('Network error. Check your connection and try again.')
    }
  }

  const clearError = () =>
    setState((current) =>
      current.status === 'failed' ? { status: 'idle' } : current,
    )

  const paySubscriptionCard = async (
    processor: 'asaas' | 'abacatepay' | 'mercadopago',
    asaas?: schemas['CustomerOrderPayAsaas'],
  ) => {
    setState({ status: 'paying' })
    try {
      const { error, response } =
        processor === 'mercadopago'
          ? await api.POST('/v1/customer-portal/orders/{id}/pay-mercadopago', {
              params: { path: { id: orderId } },
            })
          : processor === 'abacatepay'
            ? await api.POST('/v1/customer-portal/orders/{id}/pay-abacatepay', {
                params: { path: { id: orderId } },
              })
            : await api.POST('/v1/customer-portal/orders/{id}/pay-asaas', {
                params: { path: { id: orderId } },
                body: asaas ?? {},
                redirect: 'error',
                cache: 'no-store',
              })
      if (error && response.status !== 409 && response.status < 500) {
        if (asaas?.device) {
          fail(PAYMENT_FAILED)
          return
        }
        fail(extractApiErrorMessage(error, PAYMENT_FAILED))
        return
      }
    } catch {
      // A lost response does not mean the charge failed. Poll the order instead.
    }
    setState({ status: 'confirming' })
  }

  const payAsaas = (body: schemas['CustomerOrderPayAsaas']) =>
    paySubscriptionCard('asaas', body)
  const authenticateAsaas = async () => {
    const tab = window.open('about:blank', '_blank')
    if (!tab) return
    tab.opener = null
    try {
      const { data } = await api.POST(
        '/v1/customer-portal/orders/{id}/asaas-challenge',
        {
          params: { path: { id: orderId } },
          cache: 'no-store',
        },
      )
      if (!data) {
        tab.close()
        setState({ status: 'unconfirmed' })
        return
      }
      tab.location.replace(data)
    } catch {
      tab.close()
    }
    setState({ status: 'confirming' })
  }
  const payAbacatePay = () => paySubscriptionCard('abacatepay')
  const payMercadoPago = () => paySubscriptionCard('mercadopago')
  return {
    state,
    pay,
    payAsaas,
    authenticateAsaas,
    payMercadoPago,
    payAbacatePay,
    confirmRedirect,
    clearError,
  }
}
