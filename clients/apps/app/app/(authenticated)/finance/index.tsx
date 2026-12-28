import { SalesSummary } from '@/components/Home/SalesSummary'
import { Box } from '@/components/Shared/Box'
import { Text } from '@/components/Shared/Text'
import { Stack } from 'expo-router'
import { ScrollView } from 'react-native'

export default function Finance() {
  return (
    <ScrollView>
      <Stack.Screen options={{ title: 'Net sales' }} />
      <Box padding="spacing-16" gap="spacing-16" flexDirection="column">
        <SalesSummary />
        <Text>
          Sales before provider fees. Check settlement with your provider.
        </Text>
      </Box>
    </ScrollView>
  )
}
