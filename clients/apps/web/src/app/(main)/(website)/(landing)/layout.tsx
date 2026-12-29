import { CONFIG } from '@/utils/config'
import { HomepageAgentSignupHint } from '@/components/Auth/AgentSignupHint'
import { PropsWithChildren } from 'react'
import LandingLayout from '../../../../components/Landing/LandingLayout'

export const dynamic = 'force-static'
export const dynamicParams = false

const jsonLd = {
  '@context': 'https://schema.org',
  '@graph': [
    {
      '@type': 'Organization',
      '@id': `${CONFIG.FRONTEND_BASE_URL}/#organization`,
      name: 'Polar',
      url: `${CONFIG.FRONTEND_BASE_URL}/`,
      logo: {
        '@type': 'ImageObject',
        url: `${CONFIG.FRONTEND_BASE_URL}/assets/brand/app-icon.png`,
      },
      description:
        'Polar orchestrates direct payments, subscriptions and usage-based billing for software companies.',
      sameAs: ['https://github.com/polarsource', 'https://x.com/polar_sh'],
      address: {
        '@type': 'PostalAddress',
        streetAddress: '548 Market Street PMB 61301',
        addressLocality: 'San Francisco',
        addressRegion: 'CA',
        postalCode: '94104-5401',
        addressCountry: 'US',
      },
    },
    {
      '@type': 'WebSite',
      '@id': `${CONFIG.FRONTEND_BASE_URL}/#website`,
      name: 'Polar',
      url: `${CONFIG.FRONTEND_BASE_URL}/`,
      publisher: {
        '@id': `${CONFIG.FRONTEND_BASE_URL}/#organization`,
      },
    },
  ],
}

export default function Layout({ children }: PropsWithChildren) {
  return (
    <>
      <HomepageAgentSignupHint />
      <script
        type="application/ld+json"
        // oxlint-disable-next-line react/no-danger
        dangerouslySetInnerHTML={{
          __html: JSON.stringify(jsonLd).replace(/</g, '\\u003c'),
        }}
      />
      <LandingLayout>{children}</LandingLayout>
    </>
  )
}
