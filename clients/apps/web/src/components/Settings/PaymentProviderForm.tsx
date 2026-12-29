import { Button, Input, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import type { ComponentProps, ReactNode, RefObject } from 'react'

export function PaymentProviderCard({
  provider,
  active,
  sandbox,
  description,
  children,
}: {
  provider: string
  active: boolean
  sandbox: boolean
  description: ReactNode
  children: ReactNode
}) {
  return (
    <Box
      flexDirection="column"
      gap="l"
      borderRadius="l"
      borderWidth={1}
      borderStyle="solid"
      borderColor="border-primary"
      padding="xl"
    >
      <Box alignItems="center" justifyContent="between" gap="m" flexWrap="wrap">
        <Text variant="heading-xs" as="h3">
          {provider}
        </Text>
        <Text variant="caption">
          {sandbox ? 'Sandbox' : 'Production'}
          {active && ' / Default for BRL'}
        </Text>
      </Box>
      <Text color="muted" variant="caption">
        {description}
      </Text>
      {children}
    </Box>
  )
}

export function CredentialField({
  label,
  ...props
}: ComponentProps<typeof Input> & { label: string }) {
  return (
    <Box as="label" display="flex" flexDirection="column" gap="s">
      <Text as="span" variant="caption">
        {label}
      </Text>
      <Input {...props} />
    </Box>
  )
}

export function PaymentProviderForm({
  ref,
  children,
  provider,
  active,
  disabled,
  pending,
  onChange,
  onSave,
  onTest,
  onCancel,
}: {
  ref: RefObject<HTMLFormElement | null>
  children: ReactNode
  provider: string
  active: boolean
  disabled?: boolean
  pending?: 'save' | 'test'
  onChange: () => void
  onSave: () => void
  onTest: () => void
  onCancel: () => void
}) {
  return (
    <Box
      as="form"
      aria-label={`${provider} credentials`}
      ref={ref}
      flexDirection="column"
      gap="m"
      onChange={onChange}
      onSubmit={(event) => {
        event.preventDefault()
        onSave()
      }}
    >
      {children}
      <Box flexWrap="wrap" gap="s">
        <Button
          type="submit"
          disabled={disabled || !!pending}
          loading={pending === 'save'}
        >
          {active ? 'Save credentials' : `Use ${provider} for BRL`}
        </Button>
        <Button
          type="button"
          variant="secondary"
          disabled={disabled || !!pending}
          loading={pending === 'test'}
          onClick={(event) => {
            if (event.currentTarget.form?.reportValidity()) onTest()
          }}
        >
          Test connection
        </Button>
        <Button
          type="button"
          variant="ghost"
          disabled={!!pending}
          onClick={onCancel}
        >
          Cancel
        </Button>
      </Box>
    </Box>
  )
}
