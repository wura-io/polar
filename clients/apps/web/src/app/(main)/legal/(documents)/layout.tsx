import { ArticleLayout } from '@/components/Layout/Public/ArticleLayout'
import ProseWrapper from '@/components/MDX/ProseWrapper'
import { Alert } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'

export const dynamic = 'force-static'
export const dynamicParams = false

export default function DocumentLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <ArticleLayout>
      <Box flexDirection="column" gap="xl" paddingHorizontal="l">
        <Alert
          variant="info"
          title="Self-hosted installation"
          description="Upstream policies are provided for reference. Contact the operator of this installation for the terms and privacy notice that apply here."
        />
        <ProseWrapper>{children}</ProseWrapper>
      </Box>
    </ArticleLayout>
  )
}
