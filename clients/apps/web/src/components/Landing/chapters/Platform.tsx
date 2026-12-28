import { Grid } from '@polar-sh/orbit'
import { Heading, Section } from '../home/kit'
import { Plate } from '../home/Plate'

const PILLARS = [
  {
    title: 'Usage metering',
    desc: 'Every token, agent run and GPU second streams into live meters, priced and ready to bill the moment it happens.',
    docs: '/docs/concepts/usage',
    image: {
      src: '/assets/landing/platform/feature-cards.webp',
      alt: 'Dark rounded cards with bright edges tumbling through the frame, the one in focus labelled Usage Billing',
    },
  },
  {
    title: 'Direct payments',
    desc: 'Collect payments through your connected provider account.',
    docs: '/docs/features/checkout/session',
    image: {
      src: '/assets/landing/platform/checkout-plate.webp',
      alt: 'A dark payment card balanced on one corner on a lit pedestal',
    },
  },
]

export const Platform = () => (
  <Section id="platform-overview" close>
    <Heading
      title="Usage in, revenue out"
      subtitle="Polar runs everything in between"
    />
    <Grid
      templateColumns={{
        base: '1fr',
        md: 'repeat(2, 1fr)',
        xl: 'repeat(3, 1fr)',
      }}
      gap="2xl"
    >
      {PILLARS.map((pillar) => (
        <Plate
          key={pillar.title}
          title={pillar.title}
          desc={pillar.desc}
          href={pillar.docs}
          image={pillar.image}
        />
      ))}
    </Grid>
  </Section>
)
