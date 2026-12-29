import {
  Status,
  Text,
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'

export const FlaggedMaliciousStatus = () => (
  <Tooltip>
    <TooltipTrigger asChild>
      <Box as="span" flexShrink={0}>
        <Status status="Malicious file detected" color="red" size="small" />
      </Box>
    </TooltipTrigger>
    <TooltipContent side="bottom" align="start">
      <Box flexDirection="column" rowGap="xs" maxWidth={280}>
        <Text variant="caption">
          Our malware scanning flagged this file. Customers can no longer
          download it.
        </Text>
      </Box>
    </TooltipContent>
  </Tooltip>
)
