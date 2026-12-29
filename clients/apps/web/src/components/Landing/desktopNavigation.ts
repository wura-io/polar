export interface NavMenuLink {
  label: string
  href: string
  target?: '_blank'
}

export interface NavMenuSection {
  title: string
  items: NavMenuLink[]
}

export interface NavMenu {
  id: string
  title: string
  isActive?: (pathname: string) => boolean
  featured: NavMenuSection
  sections: NavMenuSection[]
}

export const navMenus: NavMenu[] = [
  {
    id: 'features',
    title: 'Features',
    isActive: (pathname) =>
      pathname === '/' || pathname.startsWith('/features'),
    featured: {
      title: 'Explore Features',
      items: [
        { label: 'Usage Billing', href: '/features/usage-billing' },
        { label: 'Subscriptions', href: '/features/subscriptions' },
      ],
    },
    sections: [
      {
        title: 'More Features',
        items: [
          { label: 'Seats', href: '/features/seats' },
          { label: 'Credits', href: '/features/credits' },
          { label: 'Trials', href: '/features/trials' },
          { label: 'Discounts', href: '/features/discounts' },
          { label: 'Cost Insights', href: '/features/cost-insights' },
          { label: 'Net sales', href: '/features/finance' },
          { label: 'Versioning', href: '/features/versioning' },
        ],
      },
    ],
  },
]
