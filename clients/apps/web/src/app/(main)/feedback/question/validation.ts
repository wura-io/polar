import { POLAR_DESCRIPTION } from '@/components/Feedback/constants'
import {
  aiTracing,
  flushAITelemetry,
  type AITracingContext,
} from '@/utils/aiTelemetry'
import { createGoogle } from '@ai-sdk/google'
import { generateObject } from 'ai'
import { z } from 'zod'

export const validationSchema = z.object({
  status: z
    .enum(['answerable', 'off_topic'])
    .describe(
      '"answerable" if the message is a question, bug report, or piece of feedback that is about Polar; "off_topic" if the message is clearly not about Polar.',
    ),
})

export type ValidationStatus = z.infer<typeof validationSchema>['status']

const VALIDATION_SYSTEM_PROMPT = `You classify incoming messages for the Polar support assistant.

About Polar:
${POLAR_DESCRIPTION}

Return one of:
- "answerable": the message is a question, a bug report, or product feedback / a feature request, and is plausibly about Polar (its product, configuration, billing, sales, integrations, account, API, or anything a Polar seller or customer would ask or report). It does not need to be phrased as a question — "Checkout fails on Safari" or "It would be great to export sales as CSV" are answerable. Vague messages like "help" or "it's broken" are also answerable: the assistant will ask for details.
- "off_topic": the message is clearly not about Polar (e.g. weather, unrelated programming questions, general chitchat, other unrelated products).

When in doubt between "answerable" and "off_topic", prefer "answerable" — we will search the docs and let the answer step decide.`

const google = createGoogle({
  apiKey: process.env.PYDANTIC_AI_GATEWAY_API_KEY,
  headers: {
    Authorization: `Bearer ${process.env.PYDANTIC_AI_GATEWAY_API_KEY}`,
  },
  baseURL: 'https://gateway-us.pydantic.dev/proxy/google-vertex/',
})

export const validateFeedbackQuestion = async (
  question: string,
  tracing: AITracingContext,
): Promise<ValidationStatus> => {
  try {
    const result = await generateObject({
      model: google('gemini-3.1-flash-lite'),
      ...aiTracing(tracing),
      schema: validationSchema,
      instructions: VALIDATION_SYSTEM_PROMPT,
      prompt: question,
    })
    return result.object.status
  } finally {
    await flushAITelemetry()
  }
}
