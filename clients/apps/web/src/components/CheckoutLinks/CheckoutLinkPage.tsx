import { useDashboardOrganization } from '@/hooks/dashboardOrganization'
import { CONFIG } from '@/utils/config'
import { schemas } from '@polar-sh/client'
import CopyToClipboardInput from '@polar-sh/ui/components/atoms/CopyToClipboardInput'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
} from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useState } from 'react'
import { toast } from '../Toast/use-toast'
import { CheckoutLinkForm } from './CheckoutLinkForm'

interface CheckoutLinkPageProps {
  checkoutLink: schemas['CheckoutLink']
}

export const CheckoutLinkPage = ({ checkoutLink }: CheckoutLinkPageProps) => {
  const organization = useDashboardOrganization()

  return (
    <Box width="100%" flexDirection="column" gap="3xl">
      <ShareCheckoutLink key={checkoutLink.id} checkoutLink={checkoutLink} />
      <CheckoutLinkForm
        checkoutLink={checkoutLink}
        organization={organization}
        onClose={() => {}}
      />
    </Box>
  )
}

const ShareCheckoutLink = ({ checkoutLink }: CheckoutLinkPageProps) => {
  const [currency, setCurrency] = useState('auto')
  const currencies = [
    ...new Set(checkoutLink.products[0]?.prices.map((p) => p.price_currency)),
  ].filter((code) =>
    checkoutLink.products.every((product) =>
      product.prices.some((price) => price.price_currency === code),
    ),
  )
  const url = new URL(checkoutLink.url)
  const selected =
    currencies.length > 1 && currencies.find((code) => code === currency)
  if (selected) url.searchParams.set('currency', selected)

  const checkoutEmbed = `
<a href="${url.href}" data-polar-checkout data-polar-checkout-theme="dark">Purchase</a>
<script src="${CONFIG.CHECKOUT_EMBED_SCRIPT_SRC}" defer data-auto-init></script>
  `.trim()

  const triggerClassName =
    'dark:data-[state=active]:bg-polar-900 data-[state=active]:bg-white w-full rounded-full!'

  return (
    <Box flexDirection="column" gap="m">
      {currencies.length > 1 && (
        <Box flexDirection="column" gap="s">
          <Text as="label" htmlFor="link-currency">
            Link currency
          </Text>
          <Select value={selected || 'auto'} onValueChange={setCurrency}>
            <SelectTrigger id="link-currency">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="auto">Automatic</SelectItem>
              {currencies.map((code) => (
                <SelectItem key={code} value={code}>
                  {code.toUpperCase()}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Box>
      )}
      <Tabs defaultValue="link">
        <TabsList className="dark:bg-polar-800 mb-4 w-full rounded-full bg-gray-100">
          <TabsTrigger className={triggerClassName} value="link">
            Link
          </TabsTrigger>
          <TabsTrigger className={triggerClassName} value="embed">
            Embed
          </TabsTrigger>
        </TabsList>

        <TabsContent value="link">
          <CopyToClipboardInput
            value={url.href}
            className="bg-white"
            onCopy={() => {
              toast({
                title: 'Copied To Clipboard',
                description: `Checkout Link was copied to clipboard`,
              })
            }}
          />
        </TabsContent>

        <TabsContent value="embed">
          <CopyToClipboardInput
            value={checkoutEmbed}
            className="bg-white"
            onCopy={() => {
              toast({
                title: 'Copied To Clipboard',
                description: `Checkout Embed was copied to clipboard`,
              })
            }}
          />
        </TabsContent>
      </Tabs>
    </Box>
  )
}
