const HOMEPAGE_MARKDOWN = `# Polar

> Polar orchestrates payments and runs billing for software products. Each seller receives payments through their own provider account.

## What Polar does

- **Usage-based billing**: ingest events such as tokens, agent runs, GPU seconds or API calls, aggregate them into real-time meters, and bill the usage at the end of each billing cycle.
- **Subscriptions, seats, trials and credits**: combine a base plan, prepaid credits and metered usage on one product. Polar draws the credits down first and bills the overage.
- **Cost insights**: attach the cost of each event, for example inference cost, and see the gross margin of every customer.
- **Checkout and customer portal**: hosted or embedded checkout, checkout links, and a self-service portal where your customers manage their subscriptions and orders.
- **Benefits**: grant license keys, file downloads, GitHub repository access, Discord roles or custom benefits when a customer pays.

## Payments and reporting

The seller is responsible for taxes, refunds and disputes. Review net sales by period, provider connection and currency. Check settlement and fund availability with the payment provider.

Use the API origin and organization token for your deployment. Configure each organization separately before accepting payments.
`

export function GET() {
  return new Response(HOMEPAGE_MARKDOWN, {
    headers: {
      'Content-Type': 'text/markdown; charset=utf-8',
      Vary: 'Accept',
    },
  })
}
