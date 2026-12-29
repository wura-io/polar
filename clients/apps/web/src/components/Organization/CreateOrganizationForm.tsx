'use client'

import { CurrencySelector } from '@/components/CurrencySelector'
import { useToast } from '@/components/Toast/use-toast'
import { useCreateOrganization } from '@/hooks/queries'
import { extractApiErrorMessage, setValidationErrors } from '@/utils/api/errors'
import { isValidationError, schemas } from '@polar-sh/client'
import { Button, Checkbox, Input, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@polar-sh/ui/components/ui/form'
import { type ReactNode, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { useForm, useWatch, useFormState } from 'react-hook-form'
import slugify from 'slugify'

type FormSchema = Pick<
  schemas['OrganizationCreate'],
  'name' | 'default_presentment_currency'
> & {
  slug: string
  terms: boolean
}

const CreateOrganizationForm = ({
  actionsContainer,
  restrictions,
  onCreated,
}: {
  actionsContainer?: HTMLElement | null
  restrictions?: ReactNode
  onCreated: (organization: schemas['Organization']) => void
}) => {
  const createOrganization = useCreateOrganization()
  const { toast } = useToast()
  const [editedSlug, setEditedSlug] = useState(false)

  const form = useForm<FormSchema>({
    defaultValues: {
      name: '',
      slug: '',
      default_presentment_currency: 'usd',
      terms: false,
    },
  })

  const { control, handleSubmit, setError, setValue } = form
  const { errors } = useFormState({ control })

  const { name, slug, terms } = useWatch({ control })

  useEffect(() => {
    if (!editedSlug && name) {
      setValue('slug', slugify(name, { lower: true, strict: true }))
    } else if (slug) {
      setValue(
        'slug',
        slugify(slug, { lower: true, trim: false, strict: true }),
      )
    }
  }, [name, editedSlug, slug, setValue])

  const onSubmit = handleSubmit(async ({ terms, ...data }) => {
    if (!terms) return
    const { data: organization, error } =
      await createOrganization.mutateAsync(data)

    if (error) {
      if (isValidationError(error.detail)) {
        setValidationErrors(error.detail, setError)
      } else if (error.detail) {
        toast({
          title: 'Organization creation failed',
          description: extractApiErrorMessage(error),
        })
      }
      return
    }

    onCreated(organization)
  })

  const fields = (
    <Box flexDirection="column" gap="l">
      <Box
        flexDirection="column"
        gap="l"
        borderRadius="l"
        backgroundColor="background-card"
        padding="xl"
      >
        <FormField
          control={control}
          name="name"
          rules={{
            required: 'Organization name is required',
            minLength: {
              value: 3,
              message: 'Name must be at least 3 characters',
            },
          }}
          render={({ field }) => (
            <FormItem className="w-full">
              <FormLabel>Organization Name</FormLabel>
              <FormControl>
                <Input {...field} placeholder="Acme Inc." />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />

        <FormField
          control={control}
          name="slug"
          rules={{
            required: 'Slug is required',
            minLength: {
              value: 3,
              message: 'Slug must be at least 3 characters',
            },
          }}
          render={({ field }) => (
            <FormItem className="w-full">
              <FormLabel>Organization Slug</FormLabel>
              <FormControl>
                <Input
                  type="text"
                  {...field}
                  placeholder="acme-inc"
                  onFocus={() => setEditedSlug(true)}
                />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />

        <FormField
          control={control}
          name="default_presentment_currency"
          rules={{ required: 'Currency is required' }}
          render={({ field }) => (
            <FormItem className="w-full">
              <FormLabel>Default payment currency</FormLabel>
              <FormControl>
                <CurrencySelector
                  value={field.value as schemas['PresentmentCurrency']}
                  onChange={field.onChange}
                />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
      </Box>

      {restrictions && (
        <Box
          flexDirection="column"
          borderRadius="l"
          backgroundColor="background-card"
          padding="xl"
        >
          {restrictions}
        </Box>
      )}

      <FormField
        control={control}
        name="terms"
        rules={{ required: 'You must accept the terms to continue' }}
        render={({ field }) => (
          <FormItem>
            <Box alignItems="start" columnGap="m">
              <Checkbox
                id="terms"
                checked={field.value}
                onCheckedChange={(checked) => {
                  setValue('terms', checked === true)
                }}
                className="mt-1"
              />
              <Box as="label" htmlFor="terms" cursor="pointer">
                <Text variant="body">
                  {restrictions
                    ? 'I understand the restrictions above and agree to'
                    : 'I agree to'}{' '}
                  Polar&rsquo;s{' '}
                  <a
                    href="/legal/master-services-terms"
                    className="text-blue-600 hover:underline dark:text-blue-400"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Terms of Service
                  </a>{' '}
                  and{' '}
                  <a
                    href="/legal/privacy-policy"
                    className="text-blue-600 hover:underline dark:text-blue-400"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Privacy Policy
                  </a>
                </Text>
              </Box>
            </Box>
            <FormMessage />
          </FormItem>
        )}
      />

      {errors.root && <Text color="danger">{errors.root.message}</Text>}
    </Box>
  )

  // OAuth embeds these fields in its consent form and supplies a separate action bar.
  const embedded = actionsContainer !== undefined
  const submit = (
    <Button
      type={embedded ? 'button' : 'submit'}
      loading={createOrganization.isPending}
      disabled={!name || !slug || name.length < 3 || slug.length < 3 || !terms}
      onClick={embedded ? onSubmit : undefined}
    >
      Create Organization
    </Button>
  )

  return (
    <Form {...form}>
      {embedded ? (
        <>
          {fields}
          {actionsContainer && createPortal(submit, actionsContainer)}
        </>
      ) : (
        <Box as="form" onSubmit={onSubmit} flexDirection="column" gap="xl">
          {fields}
          <Box justifyContent="end">{submit}</Box>
        </Box>
      )}
    </Form>
  )
}

export default CreateOrganizationForm
