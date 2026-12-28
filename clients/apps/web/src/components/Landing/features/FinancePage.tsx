'use client'

import { ConcentricDraw } from '../graphics/ConcentricDraw'
import {
  FeaturePageHeader,
  FeaturePageIntro,
  FeaturePageLayout,
  FeatureSection,
} from './FeaturePageLayout'

export const FinancePage = () => (
  <FeaturePageLayout>
    <FeaturePageHeader
      graphic={ConcentricDraw}
      title="Net sales"
      description="Track sales by period, currency and payment provider."
      docsHref="/docs/features/finance/net-sales"
    />
    <FeaturePageIntro>
      Your provider receives each payment directly in your account. The report
      measures sales performance, not how much you can withdraw.
    </FeaturePageIntro>
    <FeatureSection title="Read the report">
      Confirmed sales minus refunds and chargeback losses, plus reversals, give
      you net sales. Provider fees appear separately. If the provider has not
      reported a fee, the amount after fees stays blank.
    </FeatureSection>
    <FeatureSection title="Check a deposit">
      Export the period as CSV to reconcile sales. Check settlement dates and
      bank deposits in your provider dashboard.
    </FeatureSection>
  </FeaturePageLayout>
)
