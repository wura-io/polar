import type { schemas } from '@polar-sh/client'
import { useTranslations, type AcceptedLocale } from '@polar-sh/i18n'
import { Label } from '@polar-sh/ui/components/ui/label'
import { useEffect, useId, useRef, useState } from 'react'
import { shownToBuyer } from '../providers/CheckoutFormProvider'
import { CheckoutBanner } from './CheckoutBanner'
import { Checkbox } from './ui/Checkbox'
import { Input } from './ui/Input'

const fields = ['cardNumber', 'expirationDate', 'securityCode'] as const
type SecureField = {
  on: (event: 'ready', listener: () => void) => void
  mount: (id: string) => void
  unmount: () => void
}
type MercadoPago = {
  fields: {
    create: (
      field: (typeof fields)[number],
      options: { placeholder: string },
    ) => SecureField
    createCardToken: (data: {
      cardholderName: string
      identificationType: 'CPF'
      identificationNumber: string
    }) => Promise<{ id: string; first_six_digits: string }>
  }
  getPaymentMethods: (data: {
    bin: string
  }) => Promise<{ results: { payment_type_id: string; id: string }[] }>
}
type Constructor = new (
  key: string,
  options: { locale: 'pt-BR' },
) => MercadoPago
let sdk: Promise<Constructor> | undefined

const load = () => {
  const host = window as Window & { MercadoPago?: Constructor }
  if (host.MercadoPago) return Promise.resolve(host.MercadoPago)
  sdk ??= new Promise<Constructor>((resolve, reject) => {
    const script = document.createElement('script')
    script.src = 'https://sdk.mercadopago.com/js/v2'
    script.async = true
    script.onload = () =>
      host.MercadoPago ? resolve(host.MercadoPago) : reject()
    script.onerror = () => reject()
    document.head.appendChild(script)
  })
  return sdk
}

export const useMercadoPagoFields = (
  checkout: schemas['CheckoutPublic'],
  locale: AcceptedLocale,
) => {
  const t = useTranslations(locale)
  const prefix = `mp-${useId().replace(/[^a-zA-Z0-9]/g, '')}`
  const cpf = useRef<HTMLInputElement>(null)
  const [gateway, setGateway] = useState<MercadoPago>()
  const [failed, setFailed] = useState(false)
  const [error, setError] = useState(false)
  const [consent, setConsent] = useState(false)
  const [busy, setBusy] = useState(false)
  const submitting = useRef(false)
  const recurring = !!checkout.product?.is_recurring
  const free = !checkout.is_payment_form_required && !recurring
  const key =
    checkout.payment_method_types.includes('card') &&
    checkout.currency === 'brl'
      ? checkout.payment_processor_metadata.mercadopago_public_key
      : undefined

  useEffect(() => {
    if (!key || free) return
    let closed = false
    const mounted: SecureField[] = []
    const ready = new Set<SecureField>()
    const timeout = window.setTimeout(() => setFailed(true), 30000)
    load()
      .then((SDK) => {
        if (closed) return
        const mp = new SDK(key, { locale: 'pt-BR' })
        fields.forEach((field, index) => {
          const input = mp.fields.create(field, {
            placeholder: ['0000 0000 0000 0000', 'MM/YY', 'CVV'][index],
          })
          input.mount(`${prefix}-${field}`)
          mounted.push(input)
          input.on('ready', () => {
            if (closed) return
            ready.add(input)
            if (ready.size === fields.length) {
              window.clearTimeout(timeout)
              setGateway(mp)
            }
          })
        })
      })
      .catch(() => {
        if (!closed) setFailed(true)
      })
    return () => {
      closed = true
      window.clearTimeout(timeout)
      mounted.forEach((input) => input.unmount())
    }
  }, [key, free, prefix])

  const tokenize = async (
    name: string,
  ): Promise<schemas['CardToken'] | null> => {
    if (free) return null
    if (!gateway || submitting.current || (recurring && !consent))
      throw shownToBuyer(new Error('Card not ready'))
    submitting.current = true
    setBusy(true)
    setError(false)
    try {
      const card = await gateway.fields.createCardToken({
        cardholderName: name,
        identificationType: 'CPF',
        identificationNumber: cpf.current?.value.replace(/\D/g, '') ?? '',
      })
      const methods = await gateway.getPaymentMethods({
        bin: card.first_six_digits,
      })
      const brand = methods.results.find(
        (method) => method.payment_type_id === 'credit_card',
      )?.id
      if (
        !card.id ||
        !(
          brand === 'visa' ||
          brand === 'master' ||
          brand === 'amex' ||
          brand === 'elo' ||
          brand === 'hipercard'
        )
      )
        throw new Error()
      return { token: card.id, payment_method_id: brand }
    } catch {
      setError(true)
      throw shownToBuyer(new Error('Card tokenization failed'))
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }
  const labels = [
    t('checkout.form.mercadoPagoNumber'),
    t('checkout.form.mercadoPagoExpiry'),
    t('checkout.form.mercadoPagoSecurity'),
  ]
  const content = free ? null : !key || failed ? (
    <CheckoutBanner
      title={t(
        failed
          ? 'checkout.form.mercadoPagoLoadingError'
          : 'checkout.form.mercadoPagoUnavailable',
      )}
    />
  ) : (
    <>
      {checkout.payment_processor_metadata.mercadopago_live_mode !== 'true' && (
        <CheckoutBanner title={t('checkout.form.mercadoPagoSandbox')} />
      )}
      {fields.map((field, index) => (
        <fieldset key={field}>
          <legend>{labels[index]}</legend>
          <div
            id={`${prefix}-${field}`}
            aria-label={labels[index]}
            className="block h-10 rounded-xl border bg-white px-3 py-2 shadow-xs focus-within:ring-2"
          />
        </fieldset>
      ))}
      <Label>
        {t('checkout.form.mercadoPagoDocument')}
        <Input
          ref={cpf}
          inputMode="numeric"
          maxLength={14}
          required
          autoComplete="off"
        />
      </Label>
      {recurring && (
        <Label>
          <Checkbox
            required
            checked={consent}
            onCheckedChange={(value) => setConsent(value === true)}
          />
          {t('checkout.form.mercadoPagoConsent')}
        </Label>
      )}
      {error && <CheckoutBanner title={t('checkout.form.mercadoPagoError')} />}
    </>
  )
  return {
    content,
    tokenize,
    consent,
    ready: free || (!!gateway && !busy && !failed && (!recurring || consent)),
  }
}
