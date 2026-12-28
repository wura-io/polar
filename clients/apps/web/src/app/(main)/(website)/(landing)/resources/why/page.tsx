import { WhyPolarPage } from '@/components/Landing/resources/WhyPolarPage'
import { Metadata } from 'next'

export const metadata: Metadata = {
  title: 'How Polar works',
  description:
    'Manage subscriptions, usage and checkout with direct payments to your provider account.',
  openGraph: {
    siteName: 'Polar',
    type: 'website',
    images: [
      {
        url: 'https://polar.sh/assets/brand/polar_og.jpg',
        width: 1200,
        height: 630,
      },
    ],
  },
  twitter: {
    card: 'summary_large_image',
    images: [
      {
        url: 'https://polar.sh/assets/brand/polar_og.jpg',
        width: 1200,
        height: 630,
        alt: 'Polar',
      },
    ],
  },
}

export default function Page() {
  return <WhyPolarPage />
}
