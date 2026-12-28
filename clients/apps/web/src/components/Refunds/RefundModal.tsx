import { useCreateRefund } from '@/hooks/queries'
import { extractApiErrorMessage } from '@/utils/api/errors'
import { enums, schemas } from '@polar-sh/client'
import { formatCurrency } from '@polar-sh/currency'
import { DEFAULT_LOCALE, useTranslations } from '@polar-sh/i18n'
import {
  Button,
  Checkbox,
  InlineModalHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
} from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import MoneyInput from '@polar-sh/ui/components/atoms/MoneyInput'
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@polar-sh/ui/components/ui/form'
import { useForm, useWatch } from 'react-hook-form'
import { toast } from '../Toast/use-toast'
import { RefundReasonDisplay } from './utils'

interface RefundModalProps {
  order: schemas['Order']
  hide: () => void
  fullOnly: boolean
}

export const RefundModal = ({ order, hide, fullOnly }: RefundModalProps) => {
  const t = useTranslations(DEFAULT_LOCALE)
  const maximumRefundAmount = order.refundable_amount

  const form = useForm<schemas['RefundCreate']>({
    defaultValues: {
      amount: maximumRefundAmount,
      order_id: order.id,
      reason: 'customer_request',
      revoke_benefits: !order.subscription_id,
    },
  })

  const amount = useWatch({ control: form.control, name: 'amount' }) ?? 0
  const isMaximumRefund = amount === maximumRefundAmount
  const canRefund = maximumRefundAmount > 0 && (!fullOnly || isMaximumRefund)
  const previewTax = isMaximumRefund
    ? order.refundable_tax_amount
    : order.net_amount > 0
      ? Math.min(
          Math.round((amount * order.tax_amount) / order.net_amount),
          order.refundable_tax_amount,
        )
      : 0
  const previewTotal = amount + previewTax

  const createRefund = useCreateRefund()

  const handleRefundOrder = async (refund: schemas['RefundCreate']) => {
    if (!order || !canRefund) {
      toast({
        title: 'Refund Failed',
        description: `Order cannot be refunded`,
      })

      return
    }

    createRefund.mutateAsync(refund).then((result) => {
      const { data, error } = result
      if (error) {
        toast({
          title: 'Refund Failed',
          description: `Error creating refund: ${extractApiErrorMessage(error)}`,
        })
        return
      }
      if (data) {
        toast({
          title: 'Refund Created',
          description: `Refund for ${formatCurrency('compact')(
            data.amount,
            data.currency,
          )} created successfully`,
        })
      }
      hide()
    })
  }

  return (
    <Box flexDirection="column" overflowY="auto">
      <InlineModalHeader hide={hide}>
        <Text variant="heading-xxs" as="h2">
          Refund Order
        </Text>
      </InlineModalHeader>
      <Box flexDirection="column" gap="3xl" px="3xl" pb="5xl">
        <Text color="muted">
          {fullOnly
            ? t('refunds.asaasFullOnly')
            : 'You can refund in part or full. Your customer will see it on their bank statement in 5-10 days.'}
        </Text>

        <Form {...form}>
          <Box
            as="form"
            onSubmit={form.handleSubmit(handleRefundOrder)}
            flexDirection="column"
            gap="l"
          >
            <Box flexDirection="column" gap="l">
              <FormField
                control={form.control}
                name="amount"
                rules={{
                  required: 'Amount is required',
                  min: {
                    value: 0.01,
                    message: 'Amount must be greater than 0',
                  },
                  max: {
                    value: maximumRefundAmount,
                    message: `Amount must be less or equal to ${formatCurrency(
                      'compact',
                    )(maximumRefundAmount, order.currency)}`,
                  },
                }}
                render={({ field }) => (
                  <FormItem>
                    <Box alignItems="center" justifyContent="between">
                      <FormLabel>Amount (excl. tax)</FormLabel>
                      {canRefund && !isMaximumRefund && (
                        <button
                          type="button"
                          onClick={() =>
                            form.setValue('amount', maximumRefundAmount, {
                              shouldValidate: true,
                              shouldDirty: true,
                            })
                          }
                          className="dark:text-polar-400 dark:hover:text-polar-200 text-xs text-gray-500 underline hover:text-gray-900"
                        >
                          Refund fully
                        </button>
                      )}
                    </Box>
                    <FormControl>
                      <MoneyInput
                        placeholder={0}
                        currency={order.currency}
                        {...field}
                        disabled={fullOnly}
                      />
                    </FormControl>
                    {amount > 0 && amount <= maximumRefundAmount && (
                      <p className="dark:text-polar-400 text-xs text-gray-500">
                        Customer will be refunded{' '}
                        <span className="dark:text-polar-200 font-medium text-gray-900">
                          {formatCurrency('compact')(
                            previewTotal,
                            order.currency,
                          )}
                        </span>{' '}
                        ({formatCurrency('compact')(amount, order.currency)} +{' '}
                        {formatCurrency('compact')(previewTax, order.currency)}{' '}
                        tax)
                      </p>
                    )}
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="reason"
                rules={{
                  required: 'Reason is required',
                }}
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Reason</FormLabel>
                    <FormControl>
                      <Select
                        {...field}
                        value={field.value || ''}
                        onValueChange={field.onChange}
                      >
                        <SelectTrigger>
                          <SelectValue placeholder="Select Reason" />
                        </SelectTrigger>
                        <SelectContent>
                          {Object.values(enums.refundCreateReasonValues).map(
                            (reason) => (
                              <SelectItem key={reason} value={reason}>
                                {RefundReasonDisplay[reason]}
                              </SelectItem>
                            ),
                          )}
                        </SelectContent>
                      </Select>
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              {!order.subscription_id && (
                <FormField
                  control={form.control}
                  name="revoke_benefits"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Revoke Benefits</FormLabel>
                      <FormControl>
                        <Box alignItems="center" columnGap="s">
                          <Checkbox
                            defaultChecked={field.value}
                            onCheckedChange={field.onChange}
                          />
                          <Text>Revoke the associated customer benefits</Text>
                        </Box>
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
              )}
            </Box>
            {!fullOnly && (
              <Box
                flexDirection="column"
                backgroundColor="background-secondary"
                gap="xs"
                borderRadius="xl"
                p="m"
              >
                <Text color="muted">
                  The original payment processing fees stay deducted from your
                  balance. No additional fees are charged for the refund itself.
                </Text>
                <Text color="muted">
                  <a
                    href="https://polar.sh/docs/features/refunds"
                    className="underline hover:no-underline"
                    target="_blank"
                    rel="noreferrer noopener"
                  >
                    Learn more about refunds
                  </a>
                </Text>
              </Box>
            )}
            <Box
              gap="l"
              flexDirection={{ base: 'column', md: 'row-reverse' }}
              alignItems={{ base: 'stretch', md: 'center' }}
            >
              <Button
                type="submit"
                disabled={!canRefund}
                loading={createRefund.isPending}
              >
                Refund Order
              </Button>
              <Button variant="ghost" onClick={hide}>
                Cancel
              </Button>
            </Box>
          </Box>
        </Form>
      </Box>
    </Box>
  )
}
