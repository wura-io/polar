'use client'

import { Text } from '@polar-sh/orbit'
import { ResourceLayout, ResourceSection } from './ResourceLayout'

export const PricingPage = () => (
  <ResourceLayout
    title="Payment costs"
    toc={[
      { id: 'fees', title: 'Provider fees' },
      { id: 'report', title: 'Check a fee' },
    ]}
  >
    <ResourceSection id="fees" title="Provider fees">
      <Text>
        Your payment provider sets processing fees. Check the terms for your
        connected account. Polar does not take a percentage of your sales.
      </Text>
    </ResourceSection>
    <ResourceSection id="report" title="Check a fee">
      <Text>
        Open Net sales and select the period. Compare the amount before and
        after provider fees for each currency.
      </Text>
    </ResourceSection>
  </ResourceLayout>
)
