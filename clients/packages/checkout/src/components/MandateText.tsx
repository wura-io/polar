import {
  DEFAULT_LOCALE,
  useTranslations,
  type AcceptedLocale,
  type TranslateFn,
} from '@polar-sh/i18n'

interface MandateProps {
  isPaymentRequired: boolean
  isTrial: boolean
  isRecurring: boolean
  hasTemporaryDiscount?: boolean
  buttonLabel: string
  locale?: AcceptedLocale
}

const getMandate = (
  t: TranslateFn,
  {
    isPaymentRequired,
    isTrial,
    isRecurring,
    hasTemporaryDiscount,
  }: MandateProps,
  interpolations: { buttonLabel: string },
): string => {
  if (!isPaymentRequired) {
    return t('checkout.footer.sellerSupport')
  }
  if (isTrial) {
    return hasTemporaryDiscount
      ? t(
          'checkout.footer.sellerMandateSubscriptionTrialDiscounted',
          interpolations,
        )
      : t('checkout.footer.sellerMandateSubscriptionTrial', interpolations)
  }
  if (isRecurring) {
    return hasTemporaryDiscount
      ? t('checkout.footer.sellerMandateSubscriptionDiscounted', interpolations)
      : t('checkout.footer.sellerMandateSubscription', interpolations)
  }
  return t('checkout.footer.sellerMandateOneTime', interpolations)
}

export const MandateText = (props: MandateProps) => {
  const t = useTranslations(props.locale ?? DEFAULT_LOCALE)

  return (
    <p className="dark:text-polar-500 text-center text-xs text-gray-500">
      {getMandate(t, props, { buttonLabel: props.buttonLabel })}
    </p>
  )
}
