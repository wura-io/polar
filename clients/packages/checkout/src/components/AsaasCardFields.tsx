'use client'

import type { schemas } from '@polar-sh/client'
import { useTranslations, type AcceptedLocale } from '@polar-sh/i18n'
import { useImperativeHandle, useRef, type Ref } from 'react'
import { Input } from './ui/Input'

type Card = schemas['AsaasCardInput']
export type ReadAsaasCard = () => Card

export const asaasDevice = (): schemas['AsaasDevice'] => ({
  colorDepth: window.screen.colorDepth,
  screenHeight: window.screen.height,
  screenWidth: window.screen.width,
  timeZoneOffset: -new Date().getTimezoneOffset() / 60,
  language: navigator.language,
  userAgent: navigator.userAgent,
})

export function AsaasCardFields({
  ref,
  locale = 'en',
}: {
  ref: Ref<ReadAsaasCard>
  locale?: AcceptedLocale
}) {
  const t = useTranslations(locale)
  const fields = useRef<Partial<Record<keyof Card, HTMLInputElement>>>({})

  // Never register card data with the checkout form, its watchers or autosave.
  useImperativeHandle(ref, () => () => {
    const card = {} as Card
    for (const key of Object.keys(fields.current) as (keyof Card)[]) {
      const input = fields.current[key]
      if (!input?.reportValidity()) throw new Error('Invalid card details')
      card[key] = input.value.trim()
    }
    const code = fields.current.ccv
    if (code) code.value = ''
    return card
  })

  function field(
    key: keyof Card,
    label: string,
    autoComplete: string,
    pattern?: string,
  ) {
    return (
      <label>
        {label}
        <Input
          ref={(node) => {
            if (node) fields.current[key] = node
            else delete fields.current[key]
          }}
          type={key === 'ccv' ? 'password' : key === 'email' ? 'email' : 'text'}
          inputMode={pattern ? 'numeric' : undefined}
          pattern={pattern}
          autoComplete={autoComplete}
          required
          data-private
          data-sentry-mask
          className="ph-no-capture"
        />
      </label>
    )
  }

  return (
    <fieldset className="ph-no-capture grid gap-3" data-sentry-block>
      {field('holder_name', t('checkout.form.cardholderName'), 'cc-name')}
      {field(
        'number',
        t('checkout.form.mercadoPagoNumber'),
        'cc-number',
        '[0-9]{13,19}',
      )}
      <fieldset className="grid grid-cols-3 gap-2">
        {field(
          'expiry_month',
          t('checkout.form.asaasMonth'),
          'cc-exp-month',
          '0[1-9]|1[0-2]',
        )}
        {field(
          'expiry_year',
          t('checkout.form.asaasYear'),
          'cc-exp-year',
          '20[0-9]{2}',
        )}
        {field(
          'ccv',
          t('checkout.form.mercadoPagoSecurity'),
          'cc-csc',
          '[0-9]{3,4}',
        )}
      </fieldset>
      {field('email', t('checkout.form.asaasHolderEmail'), 'email')}
      {field(
        'cpf_cnpj',
        t('checkout.form.asaasDocument'),
        'off',
        '[0-9]{11}|[0-9]{14}',
      )}
      {field(
        'phone',
        t('checkout.form.asaasPhone'),
        'tel-national',
        '[0-9]{10,11}',
      )}
      <fieldset className="grid grid-cols-2 gap-2">
        {field(
          'postal_code',
          t('checkout.form.asaasPostalCode'),
          'postal-code',
          '[0-9]{8}',
        )}
        {field('address_number', t('checkout.form.asaasAddressNumber'), 'off')}
      </fieldset>
    </fieldset>
  )
}
