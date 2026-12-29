import { BrandPage } from '@/components/Brand/BrandPage'
import { Metadata } from 'next'

export const metadata: Metadata = {
  title: 'Brand',
  alternates: {
    canonical: '/brand',
  },
  description:
    'The Polar brand system: logo, color, typography, illustration, voice and marketing.',
  openGraph: {
    siteName: 'Polar',
    type: 'website',
    images: [
      {
        url: '/assets/brand/polar_og.jpg',
        width: 1200,
        height: 630,
      },
    ],
  },
  twitter: {
    card: 'summary_large_image',
    images: [
      {
        url: '/assets/brand/polar_og.jpg',
        width: 1200,
        height: 630,
        alt: 'Polar',
      },
    ],
  },
}

export default function Page() {
  return <BrandPage />
}
