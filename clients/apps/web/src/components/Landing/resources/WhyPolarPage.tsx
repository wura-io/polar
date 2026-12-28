'use client'

import { Text } from '@polar-sh/orbit'
import { ResourceLayout, ResourceSection } from './ResourceLayout'

export const WhyPolarPage = () => (
  <ResourceLayout
    title="How Polar works"
    toc={[
      { id: 'billing', title: 'Billing' },
      { id: 'payments', title: 'Payments' },
      { id: 'report', title: 'Reconciliation' },
    ]}
  >
    <ResourceSection id="billing" title="Billing">
      <Text>
        Define products, prices and discounts once. Polar tracks subscription
        cycles, metered usage, orders and access to benefits.
      </Text>
    </ResourceSection>
    <ResourceSection id="payments" title="Payments">
      <Text>
        Your customers pay through checkout. Your connected provider processes
        the payment in your account. You remain the seller and handle your own
        taxes.
      </Text>
    </ResourceSection>
    <ResourceSection id="report" title="Reconciliation">
      <Text>
        Use webhooks to update your app and export net sales to compare
        confirmed payments, refunds and disputes.
      </Text>
    </ResourceSection>
  </ResourceLayout>
)
