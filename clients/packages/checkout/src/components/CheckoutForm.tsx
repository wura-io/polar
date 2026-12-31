'use client'

import type { schemas } from '@polar-sh/client'
import { enums } from '@polar-sh/client'
import { useTranslations, type AcceptedLocale } from '@polar-sh/i18n'
import { AbacatePayCard, type Tokenize } from './AbacatePayCard'
import {
  AsaasCardFields,
  asaasDevice,
  type ReadAsaasCard,
} from './AsaasCardFields'
import { MandateText } from './MandateText'
import { useMercadoPagoFields } from './MercadoPagoFields'
import { Button } from './ui/Button'
import CountryPicker from './ui/CountryPicker'
import CountryStatePicker, {
  COUNTRIES_WITH_FIXED_STATE_OPTIONS,
} from './ui/CountryStatePicker'
import { usesStateLabel } from '@polar-sh/ui/lib/states'
import { Input } from './ui/Input'
import { Checkbox } from './ui/Checkbox'
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@polar-sh/ui/components/ui/form'
import { ThemingPresetProps } from '@polar-sh/ui/hooks/theming'
import { cn } from '@polar-sh/ui/lib/utils'
import type { Stripe, StripeElements } from '@stripe/stripe-js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  UseFormReturn,
  WatchObserver,
  useWatch,
  useFormState,
} from 'react-hook-form'
import { hasProductCheckout } from '../guards'
import { useDebouncedCallback } from '../hooks/debounce'
import {
  type CheckoutSubmitResult,
  errorDetail,
  flattenFormErrors,
  useCheckoutWebMCP,
} from '../hooks/webmcp'
import { isDisplayedField, isRequiredField } from '../utils/address'
import { isTemporaryDiscount } from '../utils/discount'
import {
  isShownToBuyer,
  shownToBuyer,
  useCheckoutForm,
} from '../providers/CheckoutFormProvider'
import CustomFieldInput from './CustomFieldInput'
import PolarLogo from './PolarLogo'
import { CheckoutBanner } from './CheckoutBanner'

type ContactField = 'customer_email' | 'customer_name'

interface BaseCheckoutFormProps {
  form: UseFormReturn<schemas['CheckoutUpdatePublic']>
  checkout: schemas['CheckoutPublic']
  confirm: (
    data: schemas['CheckoutConfirmStripe'],
  ) => Promise<schemas['CheckoutPublicConfirmed']>
  update: (
    data: schemas['CheckoutUpdatePublic'],
  ) => Promise<schemas['CheckoutPublic']>
  loading: boolean
  loadingLabel: string | undefined
  disabled?: boolean
  isUpdatePending?: boolean
  locale?: AcceptedLocale
  isWalletPayment?: boolean
  isPaymentFormReady?: boolean
  isPaymentFormComplete?: boolean
  beforeSubmit?: React.ReactNode
  embed?: boolean
  webMCP?: boolean
}

const BaseCheckoutForm = ({
  form,
  checkout,
  confirm,
  update,
  loading,
  loadingLabel,
  disabled,
  isUpdatePending,
  children,
  locale: localeProp,
  isWalletPayment,
  isPaymentFormReady = true,
  isPaymentFormComplete = false,
  beforeSubmit,
  embed,
  webMCP = false,
}: React.PropsWithChildren<BaseCheckoutFormProps>) => {
  const interval = hasProductCheckout(checkout)
    ? checkout.product.recurring_interval
    : null
  const { control, handleSubmit, watch, clearErrors, resetField, getValues } =
    form
  const { errors } = useFormState({ control })

  const { trialUnavailable } = useCheckoutForm()
  const [recipientName, setRecipientName] = useState('')
  const [recipientTaxId, setRecipientTaxId] = useState('')
  const [beneficiary, setBeneficiary] = useState<schemas['FiscalParty']>()
  const [useBilling, setUseBilling] = useState(false)
  const billingName = useWatch({ control, name: 'customer_billing_name' })
  const customerName = useWatch({ control, name: 'customer_name' })
  const fiscalName = useBilling
    ? billingName || customerName || ''
    : recipientName

  const discount = checkout.discount
  const isDiscountWithoutCode = discount && discount.code === null

  const { is_business_customer: isBusinessCustomer } = checkout

  const locale: AcceptedLocale = localeProp || 'en'

  const t = useTranslations(locale)

  const country = useWatch({
    control,
    name: 'customer_billing_address.country',
  })
  const billingAddressChanged = useRef(false)
  const sendBillingAddress = useCallback(async () => {
    const customerBillingAddress = getValues('customer_billing_address')
    if (!billingAddressChanged.current || !customerBillingAddress?.country) {
      return
    }
    billingAddressChanged.current = false
    clearErrors('customer_billing_address')
    try {
      await update({
        customer_billing_address: {
          ...customerBillingAddress,
          country: customerBillingAddress.country,
        },
      })
    } catch {
      /* API errors handled by provider */
    }
  }, [getValues, clearErrors, update])
  // Catches values filled without a blur, e.g. browser autofill
  const debouncedSendBillingAddress = useDebouncedCallback(
    sendBillingAddress,
    1000,
  )

  const watcher: WatchObserver<schemas['CheckoutUpdatePublic']> = useCallback(
    async (value, { name }) => {
      if (!name) {
        return
      }

      let payload: schemas['CheckoutUpdatePublic'] = {}
      // Update country, reset state when switching between select and free-text
      if (name === 'customer_billing_address.country') {
        const { customer_billing_address: customerBillingAddress } = value
        if (customerBillingAddress && customerBillingAddress.country) {
          const newCountry = customerBillingAddress.country
          const previousCountryHasFixedStates =
            !!country && COUNTRIES_WITH_FIXED_STATE_OPTIONS.includes(country)
          const nextCountryHasFixedStates =
            COUNTRIES_WITH_FIXED_STATE_OPTIONS.includes(newCountry)
          if (
            country !== newCountry &&
            (previousCountryHasFixedStates || nextCountryHasFixedStates)
          ) {
            resetField('customer_billing_address.state', { defaultValue: '' })
          }
          clearErrors('customer_billing_address')
          payload = {
            ...payload,
            customer_billing_address: {
              country: newCountry,
            },
          }
        }
      } else if (name.startsWith('customer_billing_address')) {
        billingAddressChanged.current = true
        const { country: addressCountry, state } =
          value.customer_billing_address ?? {}
        const isPickedState =
          name === 'customer_billing_address.state' &&
          !!state &&
          !!addressCountry &&
          COUNTRIES_WITH_FIXED_STATE_OPTIONS.includes(addressCountry)
        if (isPickedState) {
          await sendBillingAddress()
        } else {
          debouncedSendBillingAddress()
        }
        return
      }

      if (Object.keys(payload).length === 0) {
        return
      }

      try {
        await update(payload)
      } catch {
        /* API errors handled by provider */
      }
    },
    [
      clearErrors,
      country,
      resetField,
      update,
      sendBillingAddress,
      debouncedSendBillingAddress,
    ],
  )

  const captureContact = useCallback(
    async (name: ContactField, value: string) => {
      const contact = value.trim()
      if (!contact || checkout[name] === contact) {
        return
      }
      clearErrors(name)
      try {
        await update({ [name]: contact })
      } catch {
        /* API errors handled by provider */
      }
    },
    [checkout, update, clearErrors],
  )

  const discountCode = useWatch({ control, name: 'discount_code' })

  useEffect(() => {
    if (!discountCode && !checkout.discount) {
      clearErrors('discount_code')
    }
  }, [discountCode, checkout.discount, clearErrors])

  const updateBusinessCustomer = useCallback(
    async (isBusinessCustomer: boolean) => {
      try {
        await update({ is_business_customer: isBusinessCustomer })
      } catch {
        /* API errors handled by provider */
      }
    },
    [update],
  )

  useEffect(() => {
    const subscription = watch(watcher)
    return () => subscription.unsubscribe()
  }, [watch, watcher])

  const onSubmit = async (data: schemas['CheckoutUpdatePublic']) => {
    // Don't send undefined/null data in the custom field object to please the SDK
    const cleanedFieldData = data.custom_field_data
      ? Object.fromEntries(
          Object.entries(data.custom_field_data).filter(
            ([, value]) => value !== undefined && value !== null,
          ),
        )
      : {}

    if (
      data.discount_code === '' ||
      // Avoid overwriting a programmatically set discount without a code.
      (!data.discount_code && isDiscountWithoutCode)
    ) {
      delete data.discount_code
    }

    try {
      await confirm({
        ...data,
        ...(checkout.fiscal_required && {
          fiscal_recipient: {
            name: fiscalName,
            tax_id: recipientTaxId,
            beneficiary,
          },
        }),
        locale: localeProp,
        custom_field_data: cleanedFieldData,
      })
    } catch (error) {
      if (!isShownToBuyer(error)) {
        throw error
      }
      return error
    }
  }

  const submitForAgent = async (): Promise<CheckoutSubmitResult> => {
    let result: CheckoutSubmitResult = {
      status: 'failed',
      message: 'The checkout was not submitted',
    }
    await handleSubmit(
      async (data) => {
        const error = await onSubmit(data)
        result = error
          ? {
              status: 'failed',
              message: errorDetail(error) || 'The payment failed',
            }
          : { status: 'confirmed' }
      },
      (errors) => {
        result = { status: 'invalid', errors: flattenFormErrors(errors) }
      },
    )()
    return result
  }

  useCheckoutWebMCP({
    enabled: webMCP && !embed && !disabled,
    checkout,
    form,
    update,
    submit: submitForAgent,
    isPaymentFormReady,
    isPaymentFormComplete,
  })

  // Make sure to clear the discount code field if the discount is removed by the API
  useEffect(() => {
    if (!checkout.discount) {
      resetField('discount_code')
    }
  }, [checkout, resetField])

  const checkoutLabel = useMemo(() => {
    if (checkout.active_trial_interval) {
      return t('checkout.cta.startTrial')
    }

    if (checkout.is_payment_form_required) {
      return interval
        ? t('checkout.cta.subscribeNow')
        : t('checkout.cta.payNow')
    }

    return t('checkout.cta.getFree')
  }, [checkout, interval, t])

  const isShortUSBillingAddress =
    checkout.customer_billing_address?.country === 'US' &&
    !isDisplayedField(checkout.billing_address_fields.line1)

  return (
    <div
      className={cn(
        'flex flex-col justify-between',
        embed ? 'gap-y-8' : 'gap-y-24',
      )}
    >
      <div className={cn('flex flex-col', embed ? 'gap-y-8' : 'gap-y-12')}>
        <Form {...form}>
          <form
            onSubmit={handleSubmit(onSubmit)}
            className={cn('flex flex-col', embed ? 'gap-y-8' : 'gap-y-12')}
          >
            <div className="flex flex-col gap-y-6">
              <FormField
                control={control}
                name="customer_email"
                rules={{
                  required: t('checkout.form.fieldRequired'),
                }}
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>{t('checkout.form.email')}</FormLabel>
                    <FormControl>
                      <Input
                        type="email"
                        autoComplete="email"
                        {...field}
                        value={field.value || ''}
                        onBlur={(e) => {
                          field.onBlur()
                          if (e.target.validity.valid) {
                            captureContact('customer_email', e.target.value)
                          }
                        }}
                        disabled={checkout.customer_id !== null}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              {children}

              {checkout.is_payment_form_required && !isWalletPayment && (
                <FormField
                  control={control}
                  name="customer_name"
                  rules={{
                    required: t('checkout.form.fieldRequired'),
                  }}
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>{t('checkout.form.cardholderName')}</FormLabel>
                      <FormControl>
                        <Input
                          type="text"
                          autoComplete="name"
                          {...field}
                          value={field.value || ''}
                          onBlur={(e) => {
                            field.onBlur()
                            captureContact('customer_name', e.target.value)
                          }}
                        />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
              )}

              {(checkout.is_payment_form_required ||
                checkout.require_billing_address) && (
                <>
                  <FormItem
                    className={
                      // Hacky CSS which will be removed once the experiment (checkout_us_short_billing_address) is concluded
                      isShortUSBillingAddress
                        ? 'grid grid-cols-2 gap-x-2 [&>*]:col-span-2 [&>.grid]:col-span-1 [&>.grid+*]:col-span-1'
                        : undefined
                    }
                  >
                    <FormLabel>
                      {t('checkout.form.billingAddress.label')}
                    </FormLabel>
                    {isDisplayedField(
                      checkout.billing_address_fields.line1,
                    ) && (
                      <FormControl>
                        <FormField
                          control={control}
                          name="customer_billing_address.line1"
                          rules={{
                            required: isRequiredField(
                              checkout.billing_address_fields.line1,
                            )
                              ? t('checkout.form.fieldRequired')
                              : false,
                          }}
                          render={({ field }) => (
                            <>
                              <Input
                                type="text"
                                autoComplete="billing address-line1"
                                placeholder={t(
                                  'checkout.form.billingAddress.line1',
                                )}
                                {...field}
                                value={field.value || ''}
                                onBlur={() => {
                                  field.onBlur()
                                  void sendBillingAddress()
                                }}
                              />
                              <FormMessage />
                            </>
                          )}
                        />
                      </FormControl>
                    )}
                    {isDisplayedField(
                      checkout.billing_address_fields.line2,
                    ) && (
                      <FormControl>
                        <FormField
                          control={control}
                          name="customer_billing_address.line2"
                          rules={{
                            required: isRequiredField(
                              checkout.billing_address_fields.line2,
                            )
                              ? t('checkout.form.fieldRequired')
                              : false,
                          }}
                          render={({ field }) => (
                            <>
                              <Input
                                type="text"
                                autoComplete="billing address-line2"
                                placeholder={t(
                                  'checkout.form.billingAddress.line2',
                                )}
                                {...field}
                                value={field.value || ''}
                                onBlur={() => {
                                  field.onBlur()
                                  void sendBillingAddress()
                                }}
                              />
                              <FormMessage />
                            </>
                          )}
                        />
                      </FormControl>
                    )}
                    {(isDisplayedField(
                      checkout.billing_address_fields.postal_code,
                    ) ||
                      isDisplayedField(
                        checkout.billing_address_fields.city,
                      )) && (
                      <div
                        className={
                          isDisplayedField(
                            checkout.billing_address_fields.postal_code,
                          ) &&
                          isDisplayedField(checkout.billing_address_fields.city)
                            ? 'grid grid-cols-2 gap-x-2'
                            : 'grid grid-cols-1'
                        }
                      >
                        {isDisplayedField(
                          checkout.billing_address_fields.postal_code,
                        ) && (
                          <FormControl>
                            <FormField
                              control={control}
                              name="customer_billing_address.postal_code"
                              rules={{
                                required: isRequiredField(
                                  checkout.billing_address_fields.postal_code,
                                )
                                  ? t('checkout.form.fieldRequired')
                                  : false,
                              }}
                              render={({ field }) => (
                                <div className="space-y-2">
                                  <Input
                                    type="text"
                                    autoComplete="billing postal-code"
                                    placeholder={t(
                                      'checkout.form.billingAddress.postalCode',
                                    )}
                                    {...field}
                                    value={field.value || ''}
                                    onBlur={() => {
                                      field.onBlur()
                                      void sendBillingAddress()
                                    }}
                                  />
                                  <FormMessage />
                                </div>
                              )}
                            />
                          </FormControl>
                        )}
                        {isDisplayedField(
                          checkout.billing_address_fields.city,
                        ) && (
                          <FormControl>
                            <FormField
                              control={control}
                              name="customer_billing_address.city"
                              rules={{
                                required: isRequiredField(
                                  checkout.billing_address_fields.city,
                                )
                                  ? t('checkout.form.fieldRequired')
                                  : false,
                              }}
                              render={({ field }) => (
                                <div className="space-y-2">
                                  <Input
                                    type="text"
                                    autoComplete="billing address-level2"
                                    placeholder={t(
                                      'checkout.form.billingAddress.city',
                                    )}
                                    {...field}
                                    value={field.value || ''}
                                    onBlur={() => {
                                      field.onBlur()
                                      void sendBillingAddress()
                                    }}
                                  />
                                  <FormMessage />
                                </div>
                              )}
                            />
                          </FormControl>
                        )}
                      </div>
                    )}
                    {isDisplayedField(
                      checkout.billing_address_fields.state,
                    ) && (
                      <FormControl>
                        <FormField
                          control={control}
                          name="customer_billing_address.state"
                          rules={{
                            required: isRequiredField(
                              checkout.billing_address_fields.state,
                            )
                              ? t('checkout.form.fieldRequired')
                              : false,
                          }}
                          render={({ field }) => {
                            const statePicker = (
                              <>
                                <CountryStatePicker
                                  name={field.name}
                                  autoComplete="billing address-level1"
                                  data-testid="billing-state"
                                  country={country}
                                  value={field.value || ''}
                                  onChange={field.onChange}
                                  onBlur={() => {
                                    field.onBlur()
                                    void sendBillingAddress()
                                  }}
                                  placeholder={
                                    usesStateLabel(country)
                                      ? t('checkout.form.billingAddress.state')
                                      : t(
                                          'checkout.form.billingAddress.province',
                                        )
                                  }
                                  fallbackPlaceholder={t(
                                    'checkout.form.billingAddress.stateProvince',
                                  )}
                                />
                                <FormMessage />
                              </>
                            )
                            return isShortUSBillingAddress ? (
                              // Hacky CSS which will be removed once the experiment (checkout_us_short_billing_address) is concluded
                              <div className="flex flex-col gap-2 [&>div]:mb-0">
                                {statePicker}
                              </div>
                            ) : (
                              statePicker
                            )
                          }}
                        />
                      </FormControl>
                    )}
                    {isDisplayedField(
                      checkout.billing_address_fields.country,
                    ) && (
                      <FormControl>
                        <FormField
                          control={control}
                          name="customer_billing_address.country"
                          rules={{
                            required: isRequiredField(
                              checkout.billing_address_fields.country,
                            )
                              ? t('checkout.form.fieldRequired')
                              : false,
                          }}
                          render={({ field }) => (
                            <>
                              <CountryPicker
                                data-testid="billing-country"
                                allowedCountries={
                                  enums.addressInputCountryValues
                                }
                                name={field.name}
                                autoComplete="billing country"
                                value={field.value || undefined}
                                onChange={field.onChange}
                                placeholder={t(
                                  'checkout.form.billingAddress.country',
                                )}
                                locale={locale}
                              />
                              <FormMessage />
                            </>
                          )}
                        />
                      </FormControl>
                    )}
                    {errors.customer_billing_address?.message && (
                      <p className="text-destructive-foreground text-sm">
                        {errors.customer_billing_address.message}
                      </p>
                    )}
                  </FormItem>

                  <FormField
                    control={control}
                    name="is_business_customer"
                    render={({ field }) => (
                      <FormItem className="-mt-4">
                        <div className="flex flex-row items-center space-y-0 space-x-2">
                          <FormControl>
                            <Checkbox
                              className={cn(
                                'dark:border-polar-600 cursor-pointer border-gray-300',
                                field.value ? 'border-primary' : '',
                              )}
                              checked={field.value ? field.value : false}
                              onCheckedChange={(checked) => {
                                field.onChange(checked)
                                updateBusinessCustomer(!!checked)
                              }}
                            />
                          </FormControl>
                          <FormLabel className="dark:text-polar-400 cursor-pointer">
                            {t('checkout.form.purchasingAsBusiness')}
                          </FormLabel>
                        </div>
                        <FormMessage />
                      </FormItem>
                    )}
                  />

                  {isBusinessCustomer && (
                    <div className="dark:border-polar-700 flex flex-col gap-y-4 rounded-2xl border border-gray-200 p-4">
                      <span className="text-sm font-medium">
                        {t('checkout.form.billingDetails')}
                      </span>
                      <FormField
                        control={control}
                        name="customer_billing_name"
                        rules={{
                          required: t('checkout.form.fieldRequired'),
                        }}
                        render={({ field }) => (
                          <FormItem>
                            <FormControl>
                              <Input
                                type="text"
                                autoComplete="billing organization"
                                data-testid="business-name"
                                placeholder={t('checkout.form.businessName')}
                                {...field}
                                value={field.value || ''}
                              />
                            </FormControl>
                            <FormMessage />
                          </FormItem>
                        )}
                      />
                    </div>
                  )}
                </>
              )}
              {checkout.attached_custom_fields &&
                checkout.attached_custom_fields.map(
                  ({ custom_field, required }) => (
                    <FormField
                      key={custom_field.id}
                      control={control}
                      name={`custom_field_data.${custom_field.slug}`}
                      rules={{
                        required: required
                          ? t('checkout.form.fieldRequired')
                          : undefined,
                      }}
                      render={({ field }) => (
                        <CustomFieldInput
                          customField={custom_field}
                          required={required}
                          field={field}
                        />
                      )}
                    />
                  ),
                )}
            </div>
            {checkout.fiscal_required && (
              <fieldset
                className="ph-no-capture flex flex-col gap-3"
                data-sentry-block
              >
                <legend>{t('checkout.form.fiscalRecipient')}</legend>
                <label>
                  <input
                    type="checkbox"
                    checked={useBilling}
                    onChange={(e) => setUseBilling(e.target.checked)}
                  />
                  {t('checkout.form.fiscalUseBilling')}
                </label>
                <label>
                  {t('checkout.form.fiscalName')}
                  <Input
                    required
                    minLength={2}
                    readOnly={useBilling && !!fiscalName}
                    value={fiscalName}
                    onChange={(e) => {
                      setUseBilling(false)
                      setRecipientName(e.target.value)
                    }}
                  />
                </label>
                <label>
                  {t('checkout.form.fiscalDocument')}
                  <Input
                    required
                    maxLength={20}
                    autoComplete="off"
                    value={recipientTaxId}
                    onChange={(e) => setRecipientTaxId(e.target.value)}
                  />
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={!!beneficiary}
                    onChange={(e) =>
                      setBeneficiary(
                        e.target.checked ? { name: '', tax_id: '' } : undefined,
                      )
                    }
                  />
                  {t('checkout.form.fiscalDifferentDestination')}
                </label>
                {beneficiary && (
                  <>
                    <label>
                      {t('checkout.form.fiscalDestinationName')}
                      <Input
                        required
                        minLength={2}
                        value={beneficiary.name}
                        onChange={(e) =>
                          setBeneficiary({
                            ...beneficiary,
                            name: e.target.value,
                          })
                        }
                      />
                    </label>
                    <label>
                      {t('checkout.form.fiscalDestinationTaxId')}
                      <Input
                        required
                        autoComplete="off"
                        maxLength={20}
                        value={beneficiary.tax_id}
                        onChange={(e) =>
                          setBeneficiary({
                            ...beneficiary,
                            tax_id: e.target.value,
                          })
                        }
                      />
                    </label>
                  </>
                )}
                {'fiscal_recipient' in errors && (
                  <p role="alert">{t('checkout.form.fiscalInvalid')}</p>
                )}
              </fieldset>
            )}
            {beforeSubmit}
            {trialUnavailable && (
              <CheckoutBanner
                title={t('checkout.trialUnavailable.title')}
                description={t('checkout.trialUnavailable.description')}
                className={embed ? '-my-4' : '-my-6'}
              />
            )}
            <div className="flex w-full flex-col items-center justify-center gap-y-2">
              <Button
                type="submit"
                size="lg"
                wrapperClassNames="text-base"
                className="w-full"
                disabled={disabled || isUpdatePending || !isPaymentFormReady}
                loading={loading}
              >
                {checkoutLabel}
              </Button>
              {loading && loadingLabel && (
                <p className="dark:text-polar-500 text-sm text-gray-500">
                  {loadingLabel}
                </p>
              )}
              {disabled && !loading && (
                <p className="text-sm text-red-500 dark:text-red-500">
                  {t('checkout.cta.paymentsUnavailable')}
                </p>
              )}
              {errors.root && (
                <p className="text-destructive-foreground text-sm">
                  {errors.root.message}
                </p>
              )}
            </div>
          </form>
        </Form>
        <div>
          {checkout.payment_processor !== 'asaas' &&
            checkout.payment_processor !== 'abacatepay' &&
            checkout.payment_processor !== 'mercadopago' && (
              <MandateText
                isPaymentRequired={checkout.is_payment_form_required}
                isTrial={!!checkout.active_trial_interval}
                isRecurring={!!interval}
                hasTemporaryDiscount={isTemporaryDiscount(checkout.discount)}
                buttonLabel={checkoutLabel}
                locale={locale}
              />
            )}
        </div>
      </div>
      <footer className="dark:text-polar-600 flex w-full flex-row items-center justify-center gap-x-3 text-sm text-gray-400">
        <span>{t('checkout.footer.poweredBy')}</span>
        <PolarLogo className="h-5" />
      </footer>
    </div>
  )
}

interface CheckoutFormProps {
  form: UseFormReturn<schemas['CheckoutUpdatePublic']>
  checkout: schemas['CheckoutPublic']
  update: (
    data: schemas['CheckoutUpdatePublic'],
  ) => Promise<schemas['CheckoutPublic']>
  confirm: (
    data:
      | schemas['CheckoutConfirmStripe']
      | schemas['CheckoutConfirmAsaas']
      | schemas['CheckoutConfirmAsaasProduction']
      | schemas['CheckoutConfirmAbacatePay']
      | schemas['CheckoutConfirmMercadoPago'],
    stripe: Stripe | null,
    elements: StripeElements | null,
  ) => Promise<schemas['CheckoutPublicConfirmed']>
  loading: boolean
  loadingLabel: string | undefined
  disabled?: boolean
  isUpdatePending?: boolean
  theme?: 'light' | 'dark'
  themePreset: ThemingPresetProps
  locale?: AcceptedLocale
  beforeSubmit?: React.ReactNode
  embed?: boolean
  webMCP?: boolean
  loadStripe?: (publishableKey: string) => Promise<Stripe | null>
}

const DummyCheckoutForm = (props: CheckoutFormProps) => {
  const { checkout, disabled } = props
  return (
    <BaseCheckoutForm
      {...props}
      confirm={async () => ({
        ...checkout,
        status: 'confirmed',
        customer_session_token: '',
      })}
      update={async () => checkout}
      disabled={disabled ?? true}
    />
  )
}

const AbacatePayCheckoutForm = (props: CheckoutFormProps) => {
  const { checkout, confirm, locale = 'en' } = props
  const t = useTranslations(locale)
  const tokenize = useRef<Tokenize | null>(null)
  const [status, setStatus] = useState<'loading' | 'ready' | 'failed'>(
    'loading',
  )
  const [consent, setConsent] = useState(false)
  const [busy, setBusy] = useState(false)
  const recurring = !!checkout.product?.is_recurring
  const free = !checkout.is_payment_form_required && !recurring
  const publicKey = checkout.payment_processor_metadata.publishable_key
  const supported =
    checkout.payment_method_types.includes('card') && !!publicKey
  const ready =
    free || (supported && status === 'ready' && (!recurring || consent))

  return (
    <BaseCheckoutForm
      {...props}
      loading={props.loading || busy}
      isPaymentFormReady={ready && !busy}
      isPaymentFormComplete={ready}
      confirm={async (data) => {
        if (free) return confirm({ ...data, abacatepay: null }, null, null)
        setBusy(true)
        try {
          if (!ready || !tokenize.current) throw new Error('Card not ready')
          const card = await tokenize.current(
            data.customer_name || checkout.customer_name || '',
            data.customer_email || checkout.customer_email || '',
          )
          return confirm(
            { ...data, abacatepay: { ...card, auto_renew: consent } },
            null,
            null,
          )
        } catch {
          const message = t('checkout.form.abacatePayFailed')
          props.form.setError('root', { message })
          throw shownToBuyer(new Error(message))
        } finally {
          setBusy(false)
        }
      }}
    >
      {!free &&
        (!supported || status === 'failed' ? (
          <CheckoutBanner
            title={t(
              status === 'failed'
                ? 'checkout.form.abacatePayLoadFailed'
                : 'checkout.form.abacatePayUnavailable',
            )}
          />
        ) : (
          <>
            <AbacatePayCard
              publicKey={publicKey}
              sandbox={
                checkout.payment_processor_metadata.environment !== 'production'
              }
              amount={checkout.total_amount}
              tokenizeRef={tokenize}
              setStatus={setStatus}
              locale={locale}
            />
            {recurring && (
              <label>
                <Checkbox
                  required
                  checked={consent}
                  disabled={props.loading || busy}
                  onCheckedChange={(checked) => setConsent(checked === true)}
                />{' '}
                {t('checkout.form.abacatePayConsent')}
              </label>
            )}
          </>
        ))}
    </BaseCheckoutForm>
  )
}

const MercadoPagoCheckoutForm = (props: CheckoutFormProps) => {
  const { checkout, confirm, locale } = props
  const card = useMercadoPagoFields(checkout, locale || 'en')
  return (
    <BaseCheckoutForm
      {...props}
      confirm={async (data) =>
        confirm(
          {
            ...data,
            mercadopago_card: await card.tokenize(
              data.customer_name ?? checkout.customer_name ?? '',
            ),
            mercadopago_auto_renew: card.consent,
          },
          null,
          null,
        )
      }
      isPaymentFormReady={card.ready}
      isPaymentFormComplete={card.ready}
    >
      {card.content}
    </BaseCheckoutForm>
  )
}

const AsaasCheckoutForm = (props: CheckoutFormProps) => {
  const { checkout, confirm, locale } = props
  const t = useTranslations(locale || 'en')
  const [decline, setDecline] = useState(false)
  const readCard = useRef<ReadAsaasCard>(null)
  const live = checkout.payment_processor_metadata.environment === 'production'
  const [consented, setConsented] = useState(false)
  const recurring = checkout.product?.is_recurring
  const automatic = recurring && checkout.asaas_auto_renew_required
  const supported =
    checkout.currency === 'brl' &&
    (!live || checkout.environment === 'production') &&
    (!recurring || checkout.payment_method_types.includes('card')) &&
    checkout.product_price?.amount_type === 'fixed'

  return (
    <BaseCheckoutForm
      {...props}
      webMCP={live ? false : props.webMCP}
      confirm={async (data) => {
        if (live) {
          try {
            if (!readCard.current || window.location.protocol !== 'https:') {
              throw new Error('Secure capture unavailable')
            }
            return await confirm(
              {
                ...data,
                asaas_card: readCard.current(),
                device: asaasDevice(),
                asaas_auto_renew: !!automatic && consented,
              },
              null,
              null,
            )
          } catch (error) {
            if (isShownToBuyer(error)) throw error
            const message = t('checkout.form.asaasCardError')
            props.form.setError('root', { message })
            throw shownToBuyer(new Error(message))
          }
        }
        return confirm(
          {
            ...data,
            asaas_test_card: decline ? 'visa_declined' : 'visa',
            ...(automatic && { asaas_auto_renew: consented }),
          },
          null,
          null,
        )
      }}
      isPaymentFormReady={supported && (!automatic || consented)}
      isPaymentFormComplete={supported && (!automatic || consented)}
    >
      {!supported ? (
        <CheckoutBanner title={t('checkout.form.asaasUnsupported')} />
      ) : checkout.is_payment_form_required ? (
        <>
          {live ? (
            <AsaasCardFields ref={readCard} locale={locale} />
          ) : (
            <CheckoutBanner
              title={t('checkout.form.asaasSandbox')}
              description={
                recurring && !automatic
                  ? t('checkout.form.asaasManualRenewal')
                  : t('checkout.form.asaasTestCard')
              }
            />
          )}
          {automatic && (
            <label>
              <Checkbox
                required
                checked={consented}
                disabled={props.loading}
                onCheckedChange={(value) => setConsented(value === true)}
              />{' '}
              {t(
                live
                  ? 'checkout.form.asaasConsent'
                  : 'checkout.form.asaasAutoRenew',
              )}
            </label>
          )}
          {!live && (
            <label>
              <Checkbox
                checked={decline}
                disabled={props.loading}
                onCheckedChange={(value) => setDecline(value === true)}
              />{' '}
              {t('checkout.form.asaasDecline')}
            </label>
          )}
        </>
      ) : null}
    </BaseCheckoutForm>
  )
}

const CheckoutForm = (props: CheckoutFormProps) => {
  const {
    checkout: { payment_processor },
  } = props

  const t = useTranslations(props.locale || 'en')
  if (
    payment_processor === 'unconfigured' ||
    payment_processor === 'stripe' ||
    (payment_processor === 'asaas' && !props.checkout.is_payment_form_required)
  ) {
    return (
      <BaseCheckoutForm
        {...props}
        confirm={(data) => props.confirm(data, null, null)}
        disabled={props.disabled || props.checkout.is_payment_form_required}
      >
        {props.checkout.is_payment_form_required && (
          <CheckoutBanner title={t('checkout.form.paymentUnavailable')} />
        )}
      </BaseCheckoutForm>
    )
  }
  if (payment_processor === 'abacatepay') {
    return (
      <AbacatePayCheckoutForm
        key={`${props.checkout.id}:${props.checkout.product_id}:${props.checkout.total_amount}:${props.checkout.payment_processor_metadata.publishable_key}`}
        {...props}
      />
    )
  }
  if (payment_processor === 'mercadopago') {
    return (
      <MercadoPagoCheckoutForm
        key={`${props.checkout.id}:${props.checkout.product_id}:${props.checkout.total_amount}`}
        {...props}
      />
    )
  }
  if (payment_processor === 'asaas') {
    return (
      <AsaasCheckoutForm
        key={`${props.checkout.id}:${props.checkout.product_id}:${props.checkout.asaas_auto_renew_required}`}
        {...props}
      />
    )
  }
  return <DummyCheckoutForm {...props} />
}

export default CheckoutForm
