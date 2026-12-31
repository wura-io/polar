import type { Client, schemas } from '@polar-sh/client'
import type { ThemingPresetProps } from '@polar-sh/ui/hooks/theming'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useEffect } from 'react'
import type { UseFormReturn } from 'react-hook-form'
import { useForm } from 'react-hook-form'
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  onTestFinished,
  vi,
} from 'vitest'
import type { ProductCheckoutPublic } from '../guards'
import {
  CheckoutFormContext,
  CheckoutFormProvider,
  useCheckoutForm,
  type CheckoutFormContextProps,
} from '../providers/CheckoutFormProvider'
import {
  CheckoutContext,
  type CheckoutContextProps,
} from '../providers/CheckoutProvider'
import { createCheckout } from '../test-utils/makeCheckout'
import CheckoutForm from './CheckoutForm'

const { mockLoadStripe, ElementsCapture } = vi.hoisted(() => {
  const captureOptions = vi.fn()
  const mockLoadStripe = vi.fn<() => Promise<object | null>>(() =>
    Promise.resolve({}),
  )
  const ElementsCapture = ({
    children,
    options,
  }: {
    children: React.ReactNode
    options: unknown
  }) => {
    captureOptions(options)
    return <>{children}</>
  }
  return { mockLoadStripe, ElementsCapture, captureOptions }
})

vi.mock('@stripe/stripe-js/pure', () => ({
  loadStripe: mockLoadStripe,
}))

vi.mock('@stripe/react-stripe-js', () => ({
  Elements: ElementsCapture,
  ElementsConsumer: ({
    children,
  }: {
    children: (ctx: { stripe: unknown; elements: unknown }) => React.ReactNode
  }) => <>{children({ stripe: null, elements: null })}</>,
  PaymentElement: (props: { onReady: () => void; onLoadError: () => void }) => (
    <div data-testid="mock-payment-element">
      <button type="button" onClick={props.onReady}>
        mock ready
      </button>
      <button type="button" onClick={props.onLoadError}>
        mock load error
      </button>
    </div>
  ),
}))

beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
    // oxlint-disable-next-line typescript/no-explicit-any
  } as any
  globalThis.matchMedia ??= ((media: string) => ({
    matches: false,
    media,
    addEventListener() {},
    removeEventListener() {},
  })) as unknown as typeof matchMedia
})

afterEach(() => {
  mockLoadStripe.mockClear()
  vi.useRealTimers()
})

function FormWrapper({
  checkout,
  defaultValues,
  onForm,
  ...props
}: Omit<Parameters<typeof CheckoutForm>[0], 'form'> & {
  defaultValues?: Partial<schemas['CheckoutUpdatePublic']>
  onForm?: (form: UseFormReturn<schemas['CheckoutUpdatePublic']>) => void
}) {
  const form = useForm<schemas['CheckoutUpdatePublic']>({
    defaultValues: { customer_email: '', ...defaultValues },
  })
  // oxlint-disable-next-line react/exhaustive-deps
  useEffect(() => onForm?.(form), [])
  return <CheckoutForm form={form} checkout={checkout} {...props} />
}

const defaultProps = {
  update: vi.fn(async () => createCheckout()),
  confirm: vi.fn(async () => ({
    ...createCheckout(),
    status: 'confirmed' as const,
    customer_session_token: '',
  })),
  loading: false,
  loadingLabel: undefined,
  themePreset: {} as ThemingPresetProps,
}

const recurringProduct = {
  id: 'prod_1',
  name: 'Test',
  recurring_interval: 'month' as const,
  recurring_interval_count: null,
  is_recurring: true,
  meter_interval: null,
  meter_interval_count: null,
  trial_interval: null,
  trial_interval_count: null,
  visibility: 'public' as const,
  prices: [],
  benefits: [],
  medias: [],
  catalog_id: null,
  description: null,
  is_archived: false,
  is_current: true,
  organization_id: 'org_1',
  created_at: new Date().toISOString(),
  modified_at: null,
}

describe('CheckoutForm', () => {
  it.each(['production', 'sandbox'])(
    'requires renewal consent and successful AbacatePay authentication before confirming (%s)',
    async (environment) => {
      const card = {
        mount: vi.fn(async () => {}),
        tokenize: vi.fn(async () => ({ token: 'ctok_test' })),
        destroy: vi.fn(),
      }
      const create = vi.fn(() => card)
      vi.stubGlobal('AbacatePay', { create })
      onTestFinished(() => {
        vi.unstubAllGlobals()
      })
      const checkout = createCheckout({
        payment_processor: 'abacatepay',
        payment_processor_metadata: { publishable_key: 'pk_test', environment },
        currency: 'brl',
        payment_method_types: ['card'],
        product: recurringProduct,
        is_payment_setup_required: true,
        total_amount: 4700,
      })
      const confirm = vi.fn(defaultProps.confirm)
      const { unmount } = render(
        <FormWrapper
          checkout={checkout}
          {...defaultProps}
          confirm={confirm}
          defaultValues={{
            customer_email: 'buyer@example.com',
            customer_name: 'Test Buyer',
            customer_billing_address: { country: 'BR' },
          }}
          locale="en"
        />,
      )
      await act(async () => {})
      expect(!!screen.queryByText(/AbacatePay sandbox/)).toBe(
        environment === 'sandbox',
      )
      expect(create).toHaveBeenCalledWith({
        publicKey: 'pk_test',
        amount: 4700,
        locale: 'en',
      })
      const submit = screen.getByRole('button', { name: 'Subscribe now' })
      fireEvent.change(screen.getByLabelText('CPF or CNPJ'), {
        target: { value: '529.982.247-25' },
      })
      fireEvent.change(screen.getByLabelText('Brazilian mobile number'), {
        target: { value: '11999999999' },
      })
      expect(submit).toBeDisabled()
      expect(card.tokenize).not.toHaveBeenCalled()
      fireEvent.click(
        screen.getByRole('checkbox', { name: /authorize this merchant/ }),
      )
      let failChallenge!: () => void
      card.tokenize.mockImplementationOnce(
        () =>
          new Promise((_, reject) => {
            failChallenge = () => reject({ code: 'THREE_DS_FAILED' })
          }),
      )
      await act(async () => {
        fireEvent.click(submit)
      })
      expect(card.tokenize).toHaveBeenCalledOnce()
      expect(submit).toBeDisabled()
      expect(confirm).not.toHaveBeenCalled()
      await act(async () => {
        failChallenge()
      })
      expect(confirm).not.toHaveBeenCalled()
      expect(submit).toBeEnabled()
      await act(async () => {
        fireEvent.click(submit)
      })
      expect(card.tokenize).toHaveBeenCalledWith({
        name: 'Test Buyer',
        email: 'buyer@example.com',
        taxId: '52998224725',
        cellphone: '11999999999',
      })
      expect(confirm).toHaveBeenCalledExactlyOnceWith(
        expect.objectContaining({
          abacatepay: {
            token: 'ctok_test',
            tax_id: '52998224725',
            cellphone: '11999999999',
            auto_renew: true,
          },
        }),
        null,
        null,
      )
      expect(mockLoadStripe).not.toHaveBeenCalled()
      unmount()
      expect(card.destroy).toHaveBeenCalledOnce()
    },
  )

  it('sends only the Mercado Pago token and brand with explicit renewal consent', async () => {
    const unmount = vi.fn()
    const ready: (() => void)[] = []
    const create = vi.fn(() => ({
      mount(id: string) {
        expect(document.getElementById(id)).toBeInstanceOf(HTMLDivElement)
      },
      on(event: string, listener: () => void) {
        if (event === 'ready') ready.push(listener)
      },
      unmount,
    }))
    const createCardToken = vi.fn(async () => ({
      id: 'single-use',
      first_six_digits: '000000',
      last_four_digits: '1111',
    }))
    vi.stubGlobal(
      'MercadoPago',
      class {
        fields = { create, createCardToken }
        getPaymentMethods = async () => ({
          results: [{ id: 'visa', payment_type_id: 'credit_card' }],
        })
      },
    )
    onTestFinished(() => {
      vi.unstubAllGlobals()
    })
    const checkout = createCheckout({
      payment_processor: 'mercadopago',
      currency: 'brl',
      product: recurringProduct,
      payment_processor_metadata: { mercadopago_public_key: 'public' },
      payment_method_types: ['card'],
      is_payment_setup_required: true,
    })
    const confirm = vi.fn(defaultProps.confirm)
    const view = render(
      <FormWrapper
        checkout={checkout}
        {...defaultProps}
        confirm={confirm}
        defaultValues={{
          customer_email: 'buyer@example.com',
          customer_name: 'Test Buyer',
          customer_billing_address: { country: 'BR' },
        }}
        locale="en"
      />,
    )
    const submit = screen.getByRole('button', { name: 'Subscribe now' })
    expect(submit).toBeDisabled()
    fireEvent.change(await screen.findByLabelText('Cardholder CPF'), {
      target: { value: '12345678909' },
    })
    fireEvent.click(
      screen.getByRole('checkbox', { name: /I authorize this seller/ }),
    )
    await waitFor(() => expect(ready).toHaveLength(3))
    act(() => ready.slice(0, 2).forEach((notify) => notify()))
    expect(submit).toBeDisabled()
    act(() => ready[2]())
    expect(submit).toBeEnabled()
    await act(async () => {
      fireEvent.click(submit)
    })
    expect(create).toHaveBeenCalledTimes(3)
    expect(confirm).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        mercadopago_card: { token: 'single-use', payment_method_id: 'visa' },
        mercadopago_auto_renew: true,
      }),
      null,
      null,
    )
    expect(JSON.stringify(confirm.mock.calls)).not.toContain('12345678909')
    expect(mockLoadStripe).not.toHaveBeenCalled()
    view.unmount()
    expect(unmount).toHaveBeenCalledTimes(3)
  })

  it('keeps live Asaas fields out of autosave and masks a failed submission', async () => {
    vi.stubGlobal('location', new URL('https://checkout.example.invalid'))
    onTestFinished(() => {
      vi.unstubAllGlobals()
    })
    const checkout = createCheckout({
      payment_processor: 'asaas',
      payment_processor_metadata: { environment: 'production' },
      currency: 'brl',
      product: recurringProduct,
      asaas_auto_renew_required: true,
      is_payment_setup_required: true,
      payment_method_types: ['card'],
    })
    const update = vi.fn(async () => checkout)
    const confirm = vi.fn(async () => {
      throw new Error('sensitive-provider-response')
    })
    const view = render(
      <FormWrapper
        checkout={checkout}
        {...defaultProps}
        update={update}
        confirm={confirm}
        defaultValues={{
          customer_email: 'buyer@example.com',
          customer_name: 'Test Buyer',
          customer_billing_address: { country: 'BR' },
        }}
        locale="en"
      />,
    )
    expect(
      screen.queryByText(/Asaas sandbox|Simulate a declined card/),
    ).toBeNull()
    const inputs = view.container.querySelectorAll<HTMLInputElement>(
      'input[data-private]',
    )
    const values = [
      'Test Holder',
      '4111111111111111',
      '08',
      '2035',
      '834',
      'holder@example.invalid',
      '12345678901',
      '11912345678',
      '01234567',
      '44',
    ]
    expect(inputs).toHaveLength(values.length)
    inputs.forEach((field, index) =>
      fireEvent.change(field, { target: { value: values[index] } }),
    )
    const submit = screen.getByRole('button', { name: 'Subscribe now' })
    expect(submit).toBeDisabled()
    fireEvent.click(
      screen.getByRole('checkbox', { name: /save my card with Asaas/ }),
    )
    await act(async () => {
      fireEvent.click(submit)
    })
    expect(confirm).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        asaas_auto_renew: true,
        asaas_card: expect.objectContaining({
          number: values[1],
          ccv: values[4],
        }),
        device: expect.objectContaining({ language: navigator.language }),
      }),
      null,
      null,
    )
    expect(inputs[4]).toHaveValue('')
    expect(JSON.stringify(update.mock.calls)).not.toContain(values[1])
    expect(view.container.textContent).not.toContain(
      'sensitive-provider-response',
    )
    expect(mockLoadStripe).not.toHaveBeenCalled()
  })

  it('requires fresh consent to charge the sandbox card on renewal', async () => {
    const checkout = createCheckout({
      fiscal_required: true,
      payment_processor: 'asaas',
      currency: 'brl',
      product: recurringProduct,
      asaas_auto_renew_required: true,
      is_payment_setup_required: true,
    })
    const confirm = vi.fn(defaultProps.confirm)
    render(
      <FormWrapper
        checkout={checkout}
        {...defaultProps}
        confirm={confirm}
        defaultValues={{
          customer_email: 'buyer@example.com',
          customer_name: 'Test Buyer',
          customer_billing_address: { country: 'BR' },
        }}
        locale="en"
      />,
    )
    const submit = screen.getByRole('button', { name: 'Subscribe now' })
    expect(submit).toBeDisabled()
    fireEvent.click(
      screen.getByRole('checkbox', { name: /I authorize automatic/ }),
    )
    fireEvent.change(
      screen.getByLabelText('Full name or legal business name'),
      {
        target: { value: 'Service Recipient' },
      },
    )
    fireEvent.change(screen.getByLabelText('Recipient CPF or CNPJ'), {
      target: { value: '12.ABC.345/01DE-35' },
    })
    expect(submit).toBeEnabled()
    await act(async () => {
      fireEvent.click(submit)
    })
    expect(confirm).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        asaas_auto_renew: true,
        asaas_test_card: 'visa',
        fiscal_recipient: {
          name: 'Service Recipient',
          tax_id: '12.ABC.345/01DE-35',
        },
      }),
      null,
      null,
    )
    expect(mockLoadStripe).not.toHaveBeenCalled()
  })

  it.each([true, false])(
    'respects the server gate for manual Asaas renewals (%s)',
    (enabled) => {
      const checkout = createCheckout({
        payment_processor: 'asaas',
        currency: 'brl',
        product: recurringProduct,
        payment_method_types: enabled ? ['card'] : [],
        is_payment_form_required: true,
      })
      render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)
      if (enabled) {
        expect(
          screen.getByText(/Confirm each renewal in the customer portal/),
        ).toBeInTheDocument()
      } else {
        expect(
          screen.getByText(/does not support Asaas card payments/),
        ).toBeInTheDocument()
        expect(
          screen.queryByText(/Simulate a declined card/),
        ).not.toBeInTheDocument()
      }
      expect(mockLoadStripe).not.toHaveBeenCalled()
    },
  )

  it('offers test cards without mounting Stripe Elements on an Asaas checkout', () => {
    const checkout = createCheckout({
      payment_processor: 'asaas',
      currency: 'brl',
    })
    render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)
    expect(screen.getByText(/Asaas sandbox/)).toBeInTheDocument()
    const decline = screen.getByRole('checkbox', {
      name: 'Simulate a declined card',
    })
    fireEvent.click(decline)
    expect(decline).toBeChecked()
    expect(mockLoadStripe).not.toHaveBeenCalled()
    expect(screen.queryByTestId('mock-payment-element')).not.toBeInTheDocument()
  })

  describe('CTA button label', () => {
    it('shows "Start trial" when trial is active', () => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
        active_trial_interval: 'month',
        active_trial_interval_count: 1,
        is_payment_form_required: true,
        product: {
          ...recurringProduct,
          trial_interval: 'month',
          trial_interval_count: 1,
        },
      })

      render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)

      expect(
        screen.getByRole('button', { name: 'Start trial' }),
      ).toBeInTheDocument()
    })

    it('shows "Subscribe now" for recurring paid product', () => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
        is_payment_form_required: true,
        product: recurringProduct,
      })

      render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)

      expect(
        screen.getByRole('button', { name: 'Subscribe now' }),
      ).toBeInTheDocument()
    })

    it('shows "Pay now" for one-time paid product', () => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
        is_payment_form_required: true,
      })

      render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)

      expect(
        screen.getByRole('button', { name: 'Pay now' }),
      ).toBeInTheDocument()
    })

    it('shows "Get for free" when payment is not required', () => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
        is_payment_form_required: false,
        is_payment_required: false,
        is_free_product_price: true,
        amount: 0,
        total_amount: 0,
        net_amount: 0,
      })

      render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)

      expect(
        screen.getByRole('button', { name: 'Get for free' }),
      ).toBeInTheDocument()
    })
  })

  describe('footer mandate text', () => {
    it('shows trial mandate for trial checkout', () => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
        is_payment_form_required: true,
        active_trial_interval: 'month',
        active_trial_interval_count: 1,
      })

      render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)

      expect(
        screen.getByText(/at the end of your trial period/),
      ).toBeInTheDocument()
    })

    it('shows subscription mandate for recurring product', () => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
        is_payment_form_required: true,
        product: recurringProduct,
      })

      render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)

      expect(
        screen.getByText(/on each subsequent billing date until you cancel/),
      ).toBeInTheDocument()
    })

    it('shows one-time mandate for one-time product', () => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
        is_payment_form_required: true,
      })

      render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)

      expect(screen.getByText(/one-time charge/)).toBeInTheDocument()
    })

    it('directs questions to the seller for free products', () => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
        is_payment_form_required: false,
        is_payment_required: false,
        is_free_product_price: true,
        amount: 0,
        total_amount: 0,
        net_amount: 0,
      })

      render(<FormWrapper checkout={checkout} {...defaultProps} locale="en" />)

      expect(screen.getByText(/Contact the seller/)).toBeInTheDocument()
    })
  })

  describe('disabled state', () => {
    it('disables the submit button when disabled prop is true', () => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
      })

      render(
        <FormWrapper
          checkout={checkout}
          {...defaultProps}
          disabled={true}
          locale="en"
        />,
      )

      expect(screen.getByRole('button')).toBeDisabled()
    })
  })

  describe('WebMCP tools', () => {
    const renderWithModelContext = (
      webMCP?: boolean,
      {
        checkout: overrides,
        defaultValues,
      }: {
        checkout?: Parameters<typeof createCheckout>[0]
        defaultValues?: Partial<schemas['CheckoutUpdatePublic']>
      } = {},
    ) => {
      const registerTool = vi.fn()
      Object.defineProperty(document, 'modelContext', {
        value: { registerTool },
        configurable: true,
      })
      onTestFinished(() => {
        delete (document as Document & { modelContext?: unknown }).modelContext
      })
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
        ...overrides,
      })
      let form!: UseFormReturn<schemas['CheckoutUpdatePublic']>

      render(
        <FormWrapper
          checkout={checkout}
          {...defaultProps}
          disabled={false}
          locale="en"
          webMCP={webMCP}
          defaultValues={defaultValues}
          onForm={(f) => {
            form = f
          }}
        />,
      )

      const execute = async (name: string, input = {}) => {
        const [tool] = registerTool.mock.calls.find(
          ([tool]) => tool.name === name,
        )!
        let result = ''
        await act(async () => {
          result = await tool.execute(input)
        })
        return result
      }

      return { registerTool, form, execute }
    }

    it('does not register tools by default', () => {
      const { registerTool } = renderWithModelContext()

      expect(registerTool).not.toHaveBeenCalled()
    })

    it('registers tools when webMCP is set', () => {
      const { registerTool } = renderWithModelContext(true)

      expect(registerTool).toHaveBeenCalledWith(
        expect.objectContaining({ name: 'submit_checkout' }),
        expect.anything(),
      )
    })

    it('reports the missing required fields', async () => {
      const { execute } = renderWithModelContext(true)

      const state = JSON.parse(await execute('get_checkout_state'))

      expect(state.missing_required_fields).toEqual([
        'email',
        'name',
        'billing_address.country',
        'card_details',
      ])
    })

    it('fills in the customer details and normalizes the state', async () => {
      const { form, execute } = renderWithModelContext(true)

      await execute('set_customer_details', {
        email: 'buyer@example.com',
        billing_address: { country: 'us', state: 'California' },
      })

      expect(form.getValues('customer_email')).toBe('buyer@example.com')
      expect(form.getValues('customer_billing_address.country')).toBe('US')
      expect(form.getValues('customer_billing_address.state')).toBe('US-CA')
    })

    it('drops the state when the country changes', async () => {
      const { form, execute } = renderWithModelContext(true)

      await execute('set_customer_details', {
        billing_address: { country: 'US', state: 'CA' },
      })
      await execute('set_customer_details', {
        billing_address: { country: 'DE' },
      })

      expect(form.getValues('customer_billing_address.country')).toBe('DE')
      expect(form.getValues('customer_billing_address.state')).toBe('')
    })

    it('rejects a product that is not on offer', async () => {
      const { execute } = renderWithModelContext(true)

      expect(await execute('update_order', { product: 'Yearly' })).toMatch(
        /^No product "Yearly" in this checkout/,
      )
    })
  })

  describe('trial unavailable notice', () => {
    const renderWithTrialUnavailable = (trialUnavailable: boolean) => {
      const checkout = createCheckout({
        // oxlint-disable-next-line typescript/no-explicit-any
        payment_processor: 'dummy' as any,
      })

      render(
        <CheckoutFormContext.Provider
          value={{ trialUnavailable } as CheckoutFormContextProps}
        >
          <FormWrapper checkout={checkout} {...defaultProps} locale="en" />
        </CheckoutFormContext.Provider>,
      )
    }

    it('shows the banner when trialUnavailable is true', () => {
      renderWithTrialUnavailable(true)

      expect(
        screen.getByText('No free trial for this purchase'),
      ).toBeInTheDocument()
      expect(screen.getByText(/you'll be charged today/i)).toBeInTheDocument()
    })

    it('does not show the banner when trialUnavailable is false', () => {
      renderWithTrialUnavailable(false)

      expect(
        screen.queryByText('No free trial for this purchase'),
      ).not.toBeInTheDocument()
    })
  })

  it('resets state field when country changes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let form: UseFormReturn<schemas['CheckoutUpdatePublic']> | null = null
    const update = vi.fn(async () => createCheckout())
    const checkout = createCheckout({
      // oxlint-disable-next-line typescript/no-explicit-any
      payment_processor: 'dummy' as any,
      billing_address_fields: {
        country: 'required',
        state: 'required',
        city: 'optional',
        postal_code: 'optional',
        line1: 'optional',
        line2: 'disabled',
      },
    })

    render(
      <FormWrapper
        checkout={checkout}
        {...defaultProps}
        update={update}
        onForm={(f) => {
          form = f
        }}
        defaultValues={{
          customer_billing_address: {
            country: 'SE',
            state: 'Stockholm',
            postal_code: '12391',
            city: 'Stockholm',
            line1: 'Foo St',
          },
        }}
        locale="en"
      />,
    )

    expect(form!.getValues('customer_billing_address.state')).toBe('Stockholm')
    expect(form!.getValues('customer_billing_address.postal_code')).toBe(
      '12391',
    )
    expect(form!.getValues('customer_billing_address.city')).toBe('Stockholm')
    expect(form!.getValues('customer_billing_address.line1')).toBe('Foo St')

    await act(async () => {
      form!.setValue('customer_billing_address.country', 'US')
    })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(600)
    })

    // Only state should be reset
    expect(form!.getValues('customer_billing_address.state')).toBe('')
    expect(form!.getValues('customer_billing_address.postal_code')).toBe(
      '12391',
    )
    expect(form!.getValues('customer_billing_address.city')).toBe('Stockholm')
    expect(form!.getValues('customer_billing_address.line1')).toBe('Foo St')
  })

  it('displays validation error on billing address state field', async () => {
    let form: UseFormReturn<schemas['CheckoutUpdatePublic']> | null = null
    const checkout = createCheckout({
      // oxlint-disable-next-line typescript/no-explicit-any
      payment_processor: 'dummy' as any,
      billing_address_fields: {
        country: 'required',
        state: 'required',
        city: 'optional',
        postal_code: 'optional',
        line1: 'optional',
        line2: 'disabled',
      },
    })

    render(
      <FormWrapper
        checkout={checkout}
        {...defaultProps}
        onForm={(f) => {
          form = f
        }}
        defaultValues={{
          customer_billing_address: {
            country: 'US',
            state: 'California',
          },
        }}
        locale="en"
      />,
    )

    await act(async () => {
      form!.setError('customer_billing_address.state', {
        type: 'value_error',
        message: 'Invalid US state',
      })
    })

    expect(screen.getByText('Invalid US state')).toBeInTheDocument()
  })

  it('picks the state from a native select on touch devices, which in-app browsers cannot close mid-scroll', async () => {
    const matchMedia = vi.spyOn(window, 'matchMedia').mockImplementation(
      (media) =>
        ({
          matches: media === '(pointer: coarse)',
          media,
          addEventListener() {},
          removeEventListener() {},
        }) as unknown as MediaQueryList,
    )
    onTestFinished(() => matchMedia.mockRestore())
    let form: UseFormReturn<schemas['CheckoutUpdatePublic']> | null = null
    const checkout = createCheckout({
      // oxlint-disable-next-line typescript/no-explicit-any
      payment_processor: 'dummy' as any,
      billing_address_fields: {
        country: 'required',
        state: 'required',
        city: 'optional',
        postal_code: 'optional',
        line1: 'optional',
        line2: 'disabled',
      },
    })

    render(
      <FormWrapper
        checkout={checkout}
        {...defaultProps}
        onForm={(f) => {
          form = f
        }}
        defaultValues={{ customer_billing_address: { country: 'US' } }}
        locale="en"
      />,
    )

    const state = screen.getByTestId('billing-state')
    expect(state.tagName).toBe('SELECT')

    await act(async () => {
      fireEvent.change(state, { target: { value: 'US-VA' } })
    })

    expect(form!.getValues('customer_billing_address.state')).toBe('US-VA')
    expect(state).toHaveDisplayValue('Virginia')
  })

  it('clears billing address errors when country changes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let form: UseFormReturn<schemas['CheckoutUpdatePublic']> | null = null
    const checkout = createCheckout({
      // oxlint-disable-next-line typescript/no-explicit-any
      payment_processor: 'dummy' as any,
      billing_address_fields: {
        country: 'required',
        state: 'required',
        city: 'optional',
        postal_code: 'optional',
        line1: 'optional',
        line2: 'disabled',
      },
    })

    render(
      <FormWrapper
        checkout={checkout}
        {...defaultProps}
        onForm={(f) => {
          form = f
        }}
        defaultValues={{
          customer_billing_address: {
            country: 'US',
            state: 'California',
          },
        }}
        locale="en"
      />,
    )

    await act(async () => {
      form!.setError('customer_billing_address.state', {
        type: 'value_error',
        message: 'Invalid US state',
      })
    })

    expect(screen.getByText('Invalid US state')).toBeInTheDocument()

    await act(async () => {
      form!.setValue('customer_billing_address.country', 'CA')
    })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(600)
    })

    expect(screen.queryByText('Invalid US state')).not.toBeInTheDocument()
  })

  describe('billing address updates', () => {
    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
    })

    const renderAddressForm = () => {
      const update = vi.fn(async () => createCheckout())
      const { container } = render(
        <FormWrapper
          checkout={createCheckout({
            billing_address_fields: {
              country: 'required',
              state: 'required',
              city: 'optional',
              postal_code: 'required',
              line1: 'optional',
              line2: 'disabled',
            },
          })}
          {...defaultProps}
          update={update}
          themePreset={{ stripe: {} } as ThemingPresetProps}
          defaultValues={{
            customer_billing_address: { country: 'US', state: 'US-CO' },
          }}
          locale="en"
        />,
      )
      const postalCode = container.querySelector(
        'input[autocomplete="billing postal-code"]',
      )!
      return { update, postalCode }
    }

    it('sends the address once the field is blurred, not while typing', async () => {
      const { update, postalCode } = renderAddressForm()

      await act(async () => {
        fireEvent.change(postalCode, { target: { value: '8022' } })
        await vi.advanceTimersByTimeAsync(500)
        fireEvent.change(postalCode, { target: { value: '80220' } })
      })
      expect(update).not.toHaveBeenCalled()

      await act(async () => {
        fireEvent.blur(postalCode)
        await vi.advanceTimersByTimeAsync(1100)
      })

      expect(update).toHaveBeenCalledTimes(1)
      expect(update).toHaveBeenCalledWith({
        customer_billing_address: expect.objectContaining({
          country: 'US',
          state: 'US-CO',
          postal_code: '80220',
        }),
      })
    })

    it('sends an address filled without a blur after a pause', async () => {
      const { update, postalCode } = renderAddressForm()

      await act(async () => {
        fireEvent.change(postalCode, { target: { value: '80220' } })
        await vi.advanceTimersByTimeAsync(1100)
      })

      expect(update).toHaveBeenCalledTimes(1)
    })

    it('does not send the address when a field is blurred without changes', async () => {
      const { update, postalCode } = renderAddressForm()

      await act(async () => {
        fireEvent.blur(postalCode)
        await vi.advanceTimersByTimeAsync(1100)
      })

      expect(update).not.toHaveBeenCalled()
    })
  })

  describe('billing country updates', () => {
    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
    })

    const businessCheckout = (
      overrides: Partial<ProductCheckoutPublic> = {},
    ): ProductCheckoutPublic =>
      createCheckout({
        is_business_customer: true,
        customer_billing_address: { country: 'FR' },
        billing_address_fields: {
          country: 'required',
          state: 'required',
          city: 'optional',
          postal_code: 'optional',
          line1: 'optional',
          line2: 'disabled',
        },
        ...overrides,
      })

    const renderForm = (
      checkout: ProductCheckoutPublic,
      update: () => Promise<schemas['CheckoutPublic']> = vi.fn(async () =>
        createCheckout(),
      ),
      defaultValues?: Partial<schemas['CheckoutUpdatePublic']>,
    ) => {
      let form!: UseFormReturn<schemas['CheckoutUpdatePublic']>
      render(
        <FormWrapper
          checkout={checkout}
          {...defaultProps}
          update={update}
          onForm={(f) => {
            form = f
          }}
          themePreset={{ stripe: {} } as ThemingPresetProps}
          defaultValues={defaultValues}
          locale="en"
        />,
      )
      return { form, update }
    }

    const waitForDebounce = () =>
      act(async () => {
        await vi.advanceTimersByTimeAsync(600)
      })

    it('sends the country without stale address fields', async () => {
      const update = vi.fn(async () => createCheckout())
      const { form } = renderForm(
        createCheckout({
          billing_address_fields: {
            country: 'required',
            state: 'required',
            city: 'optional',
            postal_code: 'optional',
            line1: 'optional',
            line2: 'disabled',
          },
        }),
        update,
        {
          customer_billing_address: {
            country: 'FR',
            state: '',
          },
        },
      )

      await act(async () => {
        form.setValue('customer_billing_address.country', 'US')
      })
      await waitForDebounce()

      expect(update).toHaveBeenLastCalledWith({
        customer_billing_address: { country: 'US' },
      })
    })

    it('resets the state field when the country changes', async () => {
      const update = vi.fn(async () => createCheckout())
      const { form } = renderForm(businessCheckout(), update, {
        customer_billing_address: {
          country: 'SE',
          state: 'Stockholm',
          postal_code: '12391',
          city: 'Stockholm',
          line1: 'Foo St',
        },
      })

      await act(async () => {
        form.setValue('customer_billing_address.country', 'US')
      })
      await waitForDebounce()

      expect(form.getValues('customer_billing_address.state')).toBe('')
      expect(update).toHaveBeenLastCalledWith({
        customer_billing_address: { country: 'US' },
      })
    })
  })

  it.each(['stripe', 'unconfigured'] as const)(
    'does not start a central charge for %s',
    (payment_processor) => {
      render(
        <FormWrapper
          checkout={createCheckout({
            payment_processor,
            is_payment_form_required: true,
            payment_processor_metadata: { publishable_key: 'pk_test_123' },
          })}
          {...defaultProps}
          locale="en"
        />,
      )
      expect(screen.getByText(/Payment is unavailable/)).toBeInTheDocument()
      expect(mockLoadStripe).not.toHaveBeenCalled()
      expect(
        screen.queryByTestId('mock-payment-element'),
      ).not.toBeInTheDocument()
    },
  )

  describe('contact capture', () => {
    it('accepts checkbox toggles while a contact update is pending', async () => {
      const update = vi.fn(async () => createCheckout())
      render(
        <FormWrapper
          checkout={createCheckout()}
          {...defaultProps}
          update={update}
          isUpdatePending
          themePreset={{ stripe: {} } as ThemingPresetProps}
          locale="en"
        />,
      )

      await act(async () => {
        fireEvent.click(
          screen.getByRole('checkbox', { name: /purchasing as a business/i }),
        )
      })
      expect(update).toHaveBeenLastCalledWith({ is_business_customer: true })
      await act(async () => {
        fireEvent.click(
          screen.getByRole('checkbox', { name: /purchasing as a business/i }),
        )
      })
      expect(update).toHaveBeenLastCalledWith({ is_business_customer: false })
    })

    const rejectingUpdate = () =>
      vi.fn(async () => {
        throw new Error('rejected')
      })

    const renderForm = (
      checkout: ProductCheckoutPublic = createCheckout(),
      update: () => Promise<schemas['CheckoutPublic']> = vi.fn(async () =>
        createCheckout(),
      ),
    ) => {
      let form!: UseFormReturn<schemas['CheckoutUpdatePublic']>
      render(
        <FormWrapper
          checkout={checkout}
          {...defaultProps}
          update={update}
          onForm={(f) => {
            form = f
          }}
          themePreset={{ stripe: {} } as ThemingPresetProps}
          locale="en"
        />,
      )
      return { update, form }
    }

    const fill = (label: string, value: string) => {
      const input = screen.getByLabelText(label)
      fireEvent.change(input, { target: { value } })
      fireEvent.blur(input)
    }

    it('stores the email once the buyer leaves the field', () => {
      const { update } = renderForm()

      fill('Email', 'buyer@example.com')

      expect(update).toHaveBeenCalledWith({
        customer_email: 'buyer@example.com',
      })
    })

    it('stores the cardholder name once the buyer leaves the field', () => {
      const { update } = renderForm()

      fill('Cardholder name', 'Buyer Example')

      expect(update).toHaveBeenCalledWith({ customer_name: 'Buyer Example' })
    })

    it('submits the typed contact details on the first click, while the field is still focused', async () => {
      const checkout = createCheckout({
        payment_processor: 'asaas',
        currency: 'brl',
        payment_method_types: ['card'],
        customer_billing_address: {
          country: 'US',
          line1: null,
          line2: null,
          postal_code: null,
          city: null,
          state: null,
        },
      })
      const confirm = vi.fn(defaultProps.confirm)
      const ProviderForm = () => {
        const { form, update, isUpdatePending } = useCheckoutForm()
        return (
          <CheckoutForm
            form={form}
            checkout={checkout}
            update={update}
            confirm={confirm}
            loading={false}
            loadingLabel={undefined}
            isUpdatePending={isUpdatePending}
            themePreset={{ stripe: {} } as ThemingPresetProps}
            locale="en"
          />
        )
      }
      render(
        <CheckoutContext.Provider
          value={{
            checkout,
            refresh: vi.fn(),
            update: vi.fn<CheckoutContextProps['update']>(
              async () =>
                ({ ok: true, value: checkout }) as Awaited<
                  ReturnType<CheckoutContextProps['update']>
                >,
            ),
            confirm: vi.fn(),
            cancelPayment: vi.fn(),
            client: {} as Client,
          }}
        >
          <CheckoutFormProvider>
            <ProviderForm />
          </CheckoutFormProvider>
        </CheckoutContext.Provider>,
      )
      fireEvent.change(screen.getByLabelText('Email'), {
        target: { value: 'buyer@example.com' },
      })
      const name = screen.getByLabelText('Cardholder name')
      fireEvent.change(name, { target: { value: 'Buyer Example' } })
      const submit = screen.getByRole('button', { name: 'Pay now' })

      fireEvent.mouseDown(submit)
      await act(async () => {
        fireEvent.blur(name)
      })
      await act(async () => {
        fireEvent.mouseUp(submit)
        fireEvent.click(submit)
      })

      expect(confirm).toHaveBeenCalledExactlyOnceWith(
        expect.objectContaining({
          customer_email: 'buyer@example.com',
          customer_name: 'Buyer Example',
        }),
        null,
        null,
      )
    })

    it('waits for an address the browser reads as one', () => {
      const { update } = renderForm()

      fill('Email', 'buyer@')

      expect(update).not.toHaveBeenCalled()
    })

    it('skips a value the checkout already holds', () => {
      const { update } = renderForm(
        createCheckout({ customer_email: 'buyer@example.com' }),
      )

      fill('Email', 'buyer@example.com')

      expect(update).not.toHaveBeenCalled()
    })

    it('clears the error left by a rejected write', async () => {
      const { form } = renderForm(createCheckout(), rejectingUpdate())
      act(() => form.setError('customer_email', { message: 'Server said no' }))
      expect(screen.getByText('Server said no')).toBeInTheDocument()

      await act(async () => {
        fill('Email', 'buyer@example.com')
      })

      expect(screen.queryByText('Server said no')).not.toBeInTheDocument()
    })

    it('keeps the error the rejected write raised', async () => {
      const holder: {
        form?: UseFormReturn<schemas['CheckoutUpdatePublic']>
      } = {}
      const failingUpdate = vi.fn(async () => {
        holder.form?.setError('customer_email', {
          message:
            'buyer@example.com is not a valid email address: The domain name example.com does not accept email.',
        })
        throw new Error('rejected')
      })

      holder.form = renderForm(createCheckout(), failingUpdate).form

      await act(async () => {
        fill('Email', 'buyer@example.com')
      })

      expect(
        screen.getByText(/The domain name example.com does not accept email/),
      ).toBeInTheDocument()
    })

    it('stores the value again after a rejected write', async () => {
      const { update } = renderForm(createCheckout(), rejectingUpdate())

      await act(async () => {
        fill('Email', 'buyer@example.com')
      })
      await act(async () => {
        fireEvent.blur(screen.getByLabelText('Email'))
      })

      expect(update).toHaveBeenCalledTimes(2)
    })

    it('keeps server validation errors visible when update rejects', async () => {
      let form!: UseFormReturn<schemas['CheckoutUpdatePublic']>
      const update = vi.fn(async () => {
        form.setError('customer_email', {
          type: 'validation_error',
          message: 'Email is not deliverable',
        })
        throw new Error('validation failed')
      })
      render(
        <FormWrapper
          checkout={createCheckout()}
          {...defaultProps}
          update={update}
          onForm={(f) => {
            form = f
          }}
          themePreset={{ stripe: {} } as ThemingPresetProps}
          locale="en"
        />,
      )

      await act(async () => {
        fill('Email', 'undeliverable@example.com')
      })

      expect(update).toHaveBeenCalledWith({
        customer_email: 'undeliverable@example.com',
      })
      expect(screen.getByText('Email is not deliverable')).toBeInTheDocument()
    })

    it('clears a stale error and shows the new server error on retry', async () => {
      let form!: UseFormReturn<schemas['CheckoutUpdatePublic']>
      const update = vi.fn(async () => {
        form.setError('customer_email', {
          type: 'validation_error',
          message: 'This domain does not accept email',
        })
        throw new Error('validation failed')
      })
      render(
        <FormWrapper
          checkout={createCheckout()}
          {...defaultProps}
          update={update}
          onForm={(f) => {
            form = f
          }}
          themePreset={{ stripe: {} } as ThemingPresetProps}
          locale="en"
        />,
      )

      act(() =>
        form.setError('customer_email', { message: 'Previous server error' }),
      )
      expect(screen.getByText('Previous server error')).toBeInTheDocument()

      await act(async () => {
        fill('Email', 'undeliverable@example.com')
      })

      expect(
        screen.queryByText('Previous server error'),
      ).not.toBeInTheDocument()
      expect(
        screen.getByText('This domain does not accept email'),
      ).toBeInTheDocument()
    })
  })
})
