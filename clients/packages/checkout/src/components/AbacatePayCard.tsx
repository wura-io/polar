import { type AcceptedLocale, useTranslations } from '@polar-sh/i18n'
import { useEffect, useRef, type RefObject } from 'react'
import { CheckoutBanner } from './CheckoutBanner'
import { Input } from './ui/Input'

interface Payer {
  name: string
  email: string
  taxId: string
  cellphone: string
}

interface HostedCard {
  mount: (target: HTMLElement) => Promise<void>
  tokenize: (customer: Payer) => Promise<{ token: string }>
  destroy: () => void
}

interface AbacatePay {
  create: (options: {
    publicKey: string
    amount: number
    locale: 'pt' | 'en' | 'es'
  }) => HostedCard
}

declare global {
  interface Window {
    AbacatePay?: AbacatePay
  }
}

let loading: Promise<AbacatePay> | undefined

const loadScript = () => {
  if (window.AbacatePay) return Promise.resolve(window.AbacatePay)
  if (!loading) {
    loading = new Promise<AbacatePay>((resolve, reject) => {
      const script = document.createElement('script')
      script.src = 'https://abacatepay.com/abacatepay.js'
      script.async = true
      script.onload = () =>
        window.AbacatePay ? resolve(window.AbacatePay) : reject()
      script.onerror = () => reject()
      document.head.appendChild(script)
    }).catch(() => {
      loading = undefined
      throw new Error('Unable to load AbacatePay')
    })
  }
  return loading
}

export type Tokenize = (
  name: string,
  email: string,
) => Promise<{
  token: string
  tax_id: string
  cellphone: string
}>

export const AbacatePayCard = ({
  publicKey,
  amount,
  sandbox,
  locale,
  tokenizeRef,
  setStatus,
}: {
  publicKey: string
  amount: number
  sandbox: boolean
  locale: AcceptedLocale
  tokenizeRef: RefObject<Tokenize | null>
  setStatus: (status: 'ready' | 'failed') => void
}) => {
  const t = useTranslations(locale)
  const container = useRef<HTMLElement>(null)
  const documentId = useRef<HTMLInputElement>(null)
  const phone = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let disposed = false
    let form: HostedCard | undefined
    const mount = async () => {
      const sdk = await loadScript()
      if (disposed || !container.current) return
      const card = sdk.create({
        publicKey,
        amount,
        locale: locale.startsWith('pt')
          ? 'pt'
          : locale.startsWith('es')
            ? 'es'
            : 'en',
      })
      form = card
      await card.mount(container.current)
      if (disposed) return
      tokenizeRef.current = async (name, email) => {
        const taxId = documentId.current?.value.replace(/\D/g, '') ?? ''
        const cellphone = phone.current?.value.replace(/\D/g, '') ?? ''
        const { token } = await card.tokenize({ name, email, taxId, cellphone })
        if (disposed || !token?.startsWith('ctok_'))
          throw new Error('Invalid card token')
        return { token, tax_id: taxId, cellphone }
      }
      setStatus('ready')
    }
    void mount().catch(() => {
      if (!disposed) setStatus('failed')
    })
    return () => {
      disposed = true
      tokenizeRef.current = null
      form?.destroy()
    }
  }, [publicKey, amount, locale, tokenizeRef, setStatus])

  return (
    <>
      {sandbox && (
        <CheckoutBanner title={t('checkout.form.abacatePaySandbox')} />
      )}
      <label>
        {t('checkout.form.abacatePayDocument')}
        <Input
          ref={documentId}
          required
          inputMode="numeric"
          autoComplete="off"
          maxLength={18}
        />
      </label>
      <label>
        {t('checkout.form.abacatePayPhone')}
        <Input
          ref={phone}
          required
          type="tel"
          autoComplete="tel"
          maxLength={20}
        />
      </label>
      <section ref={container} aria-label="AbacatePay" />
    </>
  )
}
