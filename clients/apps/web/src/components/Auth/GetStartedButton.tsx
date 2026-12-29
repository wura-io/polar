'use client'

import { usePostHog } from '@/hooks/posthog'
import { Button, Modal } from '@polar-sh/orbit'
import { KeyboardArrowRight } from '@polar-sh/orbit/icons'
import { ComponentProps, FormEvent } from 'react'
import { twMerge } from 'tailwind-merge'
import { useModal } from '../Modal/useModal'
import { AuthModal } from './AuthModal'

interface GetStartedButtonProps extends ComponentProps<typeof Button> {
  text?: string
  /** Tighter horizontal padding and icon gap, for compact places like the nav. */
  condensed?: boolean
}

const GetStartedButton = ({
  text: _text,
  wrapperClassNames,
  size = 'lg',
  condensed = false,
  className,
  ...props
}: GetStartedButtonProps) => {
  const posthog = usePostHog()
  const { isShown: isModalShown, hide: hideModal, show: showModal } = useModal()
  const text = _text || 'Get Started'

  const onClick = () => {
    posthog.capture('global:user:signup:click')
    showModal()
  }

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    e.stopPropagation()
    onClick()
  }

  return (
    <>
      <Button
        wrapperClassNames={twMerge(
          'flex flex-row items-center',
          condensed ? 'gap-x-1' : 'gap-x-2',
          wrapperClassNames,
        )}
        size={size}
        onClick={onClick}
        onSubmit={onSubmit}
        className={twMerge(condensed && 'px-4', className)}
        {...props}
      >
        {text}
        <KeyboardArrowRight
          className={size === 'lg' ? 'text-lg' : 'text-md'}
          fontSize="inherit"
        />
      </Button>

      <Modal
        title="Get started"
        isShown={isModalShown}
        hide={hideModal}
        modalContent={<AuthModal returnTo="/dashboard" signup />}
        className="lg:w-full lg:max-w-[480px]"
      />
    </>
  )
}

export default GetStartedButton
