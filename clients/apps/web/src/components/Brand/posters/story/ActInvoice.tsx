import { Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import {
  PosterBody,
  PosterFrame,
  PosterHeader,
  PosterHeadline,
  PosterMono,
  PosterRule,
} from '../PosterFrame'

const LINES: [string, string][] = [
  ['tokens.out × 1,204,318', '$2.41'],
  ['Seats × 3', '$36.00'],
  ['Discount', '-$10.00'],
]

/** 22. The invoice, assembled from everything that came before. */
export const InvoicePoster = () => (
  <PosterFrame surface="snow" signed>
    <PosterBody>
      <Box flexDirection="column" rowGap="l">
        <PosterHeader>INVOICE 0042</PosterHeader>
        <PosterRule />
        <Box flexDirection="column" rowGap="s">
          {LINES.map(([label, amount]) => (
            <Box key={label} justifyContent="between" columnGap="l">
              <PosterMono dim>{label}</PosterMono>
              <PosterMono>{amount}</PosterMono>
            </Box>
          ))}
        </Box>
        <PosterRule />
        <Box justifyContent="between" alignItems="baseline">
          <PosterMono>TOTAL</PosterMono>
          <Text variant="heading-xs" as="span" color="inherit" tabularNums>
            $28.41
          </Text>
        </Box>
      </Box>
      <PosterHeadline primary="One invoice," secondary="nothing typed in" />
    </PosterBody>
  </PosterFrame>
)
