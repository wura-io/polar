import { StaticImage } from '@/components/Image/StaticImage'
import { Box } from '@polar-sh/orbit/Box'
import type { ReactNode } from 'react'

export type OnboardingImage = 'claim' | 'authorize' | 'token'

export const OnboardingPanel = ({
  image,
  children,
}: {
  image: OnboardingImage
  children?: ReactNode
}) => (
  <Box
    as="aside"
    display={{ base: 'none', lg: 'flex' }}
    position="fixed"
    top={0}
    right={0}
    bottom={0}
    left="50%"
    zIndex={30}
    padding="l"
  >
    <Box
      position="relative"
      flex={1}
      overflow="hidden"
      borderRadius="xl"
      backgroundColor="background-secondary"
      flexDirection="column"
      justifyContent="end"
      padding="2xl"
    >
      <StaticImage
        src={`/assets/onboarding/polar_onboarding_${image}.jpg`}
        alt=""
        fill
        priority
        unoptimized
        className="animate-in fade-in object-cover duration-1000 ease-out"
      />
      {children}
    </Box>
  </Box>
)
