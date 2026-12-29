'use client'

import { MemoizedMarkdown } from '@/components/Markdown/MemoizedMarkdown'
import { useOptionalDashboardOrganization } from '@/hooks/dashboardOrganization'
import { Box } from '@polar-sh/orbit/Box'
import type { UIMessage } from 'ai'

import { extractText } from './messages'

const normalizeAssistantLinks = (text: string, segment?: string): string =>
  text.replace(
    /\[([^\]]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g,
    (match, label: string, url: string) => {
      if (url.startsWith('/to/dashboard/') && segment) {
        return `[${label}](/dashboard/${segment}/${url.slice('/to/dashboard/'.length)})`
      }
      return url.startsWith('/to/') || url.startsWith('#') ? match : label
    },
  )

export const ChatMessageBubble = ({ message }: { message: UIMessage }) => {
  const organization = useOptionalDashboardOrganization()
  const text = extractText(message)
  if (!text) return null

  if (message.role === 'user') {
    return (
      <Box
        display="block"
        alignSelf="end"
        backgroundColor="background-card"
        borderRadius="l"
        paddingHorizontal="l"
        paddingVertical="s"
      >
        <p className="text-sm">{text}</p>
      </Box>
    )
  }

  return (
    <div className="prose prose-sm dark:prose-invert">
      <MemoizedMarkdown
        content={normalizeAssistantLinks(text, organization?.slug)}
      />
    </div>
  )
}
