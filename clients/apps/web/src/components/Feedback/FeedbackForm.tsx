import { schemas } from '@polar-sh/client'
import { Box } from '@polar-sh/orbit/Box'
import { Button } from '@polar-sh/orbit'
import { TextArea } from '@polar-sh/orbit'
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@polar-sh/ui/components/ui/form'
import { useState } from 'react'
import { useForm } from 'react-hook-form'

import type { ValidationStatus } from '@/app/(main)/feedback/question/validation'

import { MAX_MESSAGE_LENGTH, REJECTION_OFF_TOPIC_TEXT } from './constants'

interface FormSchema {
  message: string
}

export const FeedbackForm = ({
  organization,
  conversationId,
  onAskQuestion,
  onCancel,
}: {
  organization: schemas['Organization']
  conversationId: string
  onAskQuestion: (message: string) => void
  onCancel: () => void
}) => {
  const form = useForm<FormSchema>({
    defaultValues: {
      message: '',
    },
  })

  const { control, handleSubmit } = form

  const [isValidating, setIsValidating] = useState(false)
  const [validationOutcome, setValidationOutcome] = useState<string | null>(
    null,
  )

  const validate = async (
    message: string,
  ): Promise<ValidationStatus | null> => {
    try {
      const response = await fetch('/feedback/question/validate', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message,
          conversationId,
          organizationId: organization.id,
        }),
      })
      if (!response.ok) {
        return null
      }
      const { status } = (await response.json()) as {
        status: ValidationStatus
      }
      return status
    } catch {
      return null
    }
  }

  const onSubmit = async (formData: FormSchema) => {
    setValidationOutcome(null)
    setIsValidating(true)
    const status = await validate(formData.message)
    setIsValidating(false)

    if (status === 'off_topic') {
      setValidationOutcome(REJECTION_OFF_TOPIC_TEXT)
      return
    }
    onAskQuestion(formData.message)
  }

  return (
    <Form {...form}>
      <form
        onSubmit={handleSubmit(onSubmit)}
        className="flex flex-col gap-6 pb-8"
      >
        <FormField
          control={control}
          name="message"
          rules={{
            required: 'Message is required',
            minLength: { value: 10, message: 'At least 10 characters' },
            maxLength: { value: 5000, message: 'At most 5000 characters' },
          }}
          render={({ field }) => (
            <FormItem className="w-full">
              <div className="flex flex-row items-center justify-between">
                <FormLabel>Message</FormLabel>
                <span className="dark:text-polar-400 text-sm text-gray-400">
                  {(field.value ?? '').length} / {MAX_MESSAGE_LENGTH}
                </span>
              </div>
              <FormControl>
                <TextArea
                  {...field}
                  placeholder="Tell us what's on your mind..."
                  onChange={(event) => {
                    field.onChange(event)
                    if (validationOutcome) {
                      setValidationOutcome(null)
                    }
                  }}
                  onKeyDown={(event) => {
                    if (
                      event.key === 'Enter' &&
                      !event.shiftKey &&
                      !event.metaKey &&
                      !event.ctrlKey &&
                      !event.altKey &&
                      !event.nativeEvent.isComposing
                    ) {
                      event.preventDefault()
                      handleSubmit(onSubmit)()
                    }
                  }}
                />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />

        {validationOutcome && (
          <Box
            display="block"
            borderRadius="l"
            backgroundColor="background-warning"
            color="text-warning"
            padding="l"
          >
            <p className="text-sm">{validationOutcome}</p>
          </Box>
        )}

        <Box justifyContent="end" gap="s">
          <Button
            type="button"
            variant="ghost"
            onClick={onCancel}
            disabled={isValidating}
          >
            Cancel
          </Button>
          <Button type="submit" loading={isValidating} disabled={isValidating}>
            Send
          </Button>
        </Box>
      </form>
    </Form>
  )
}
