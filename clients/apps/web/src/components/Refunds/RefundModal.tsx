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
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { toast } from '../Toast/use-toast'
import { RefundReasonDisplay } from './utils'

interface RefundModalProps {
  order: schemas['Order']
  partial?: boolean
  hide: () => void
}

export const RefundModal = ({
  order,
  partial = false,
  hide,
}: RefundModalProps) => {
  const t = useTranslations(DEFAULT_LOCALE)
  const maximumRefundAmount = order.refundable_amount
  const [requestId] = useState(() => crypto.randomUUID())

  const form = useForm<schemas['RefundCreate']>({
    defaultValues: {
      amount: maximumRefundAmount,
      order_id: order.id,
      idempotency_key: requestId,
      reason: 'customer_request',
      revoke_benefits: !partial && !order.subscription_id,
    },
  })

  const canRefund =
    maximumRefundAmount > 0 &&
    (partial || maximumRefundAmount === order.net_amount)

  const createRefund = useCreateRefund()

  const handleRefundOrder = async (refund: schemas['RefundCreate']) => {
    if (!order || !canRefund) {
      toast({
        title: 'Refund Failed',
        description: `Order cannot be refunded`,
      })

      return
    }

    if (createRefund.isPending) return
    await createRefund.mutateAsync(refund).then((result) => {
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
        {!partial && <Text color="muted">{t('refunds.fullOnly')}</Text>}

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
                    value: 1,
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
                    <FormLabel>Amount</FormLabel>
                    <FormControl>
                      <MoneyInput
                        placeholder={0}
                        currency={order.currency}
                        {...field}
                        disabled={!partial}
                      />
                    </FormControl>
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
            <Box
              gap="l"
              flexDirection={{ base: 'column', md: 'row-reverse' }}
              alignItems={{ base: 'stretch', md: 'center' }}
            >
              <Button
                type="submit"
                disabled={!canRefund || createRefund.isPending}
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
