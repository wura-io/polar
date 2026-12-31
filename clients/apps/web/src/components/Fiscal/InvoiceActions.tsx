'use client'

import { extractApiErrorMessage } from '@/utils/api/errors'
import { api } from '@/utils/client'
import { Client, ClientResponseError, schemas, unwrap } from '@polar-sh/client'
import { Alert, Button, Input, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

type Invoice = schemas['FiscalInvoice'] | schemas['CustomerFiscalInvoice']
type Action = schemas['FiscalAction']['action']

export function InvoiceActions({
  invoice,
  organizationId,
  portal,
}: {
  invoice: Invoice
  organizationId?: string
  portal?: Client
}) {
  const client = useQueryClient()
  const [action, setAction] = useState<Action>()
  const resolve = useMutation({
    mutationFn: async (fields: FormData) => {
      const name = String(fields.get('name') ?? '')
      const tax_id = String(fields.get('tax_id') ?? '')
      if (portal && invoice.subscription_id) {
        const result = await portal.PUT(
          '/v1/customer-portal/fiscal/subscriptions/{subscription_id}/recipient',
          {
            params: { path: { subscription_id: invoice.subscription_id } },
            body: { name, tax_id },
          },
        )
        if (result.error) throw new Error('Invalid service recipient')
      } else if (organizationId && action) {
        await unwrap(
          api.POST('/v1/organizations/{id}/fiscal/{document_id}/resolve', {
            params: { path: { id: organizationId, document_id: invoice.id } },
            body: {
              action,
              reason: String(fields.get('reason')),
              recipient: name || tax_id ? { name, tax_id } : null,
            },
          }),
        )
      }
    },
    onSuccess: async () => {
      setAction(undefined)
      await client.invalidateQueries({ queryKey: ['fiscal-invoices'] })
    },
    gcTime: 0,
  })
  const download = useMutation({
    mutationFn: async (extension: 'pdf' | 'xml') => {
      const params = { path: { document_id: invoice.id, extension } }
      const file = portal
        ? await unwrap(
            portal.GET('/v1/customer-portal/fiscal/{document_id}/{extension}', {
              params,
              cache: 'no-store',
            }),
          )
        : await unwrap(
            api.GET('/v1/fiscal/{document_id}/{extension}', {
              params,
              cache: 'no-store',
            }),
          )
      window.location.assign(file.url)
    },
  })
  const authorized = invoice.status === 'authorized'
  const actions: Action[] = authorized ? ['cancel', 'replace'] : ['retry']
  if (
    'review' in invoice &&
    invoice.review &&
    invoice.review !== 'missing_recipient' &&
    invoice.status !== 'rejected'
  )
    actions.push('keep')
  const closed =
    ['canceled', 'replaced'].includes(invoice.status) ||
    ('review' in invoice &&
      ['replacement_pending', 'dps_collision'].includes(invoice.review ?? ''))
  return (
    <Box flexDirection="column" gap="m">
      <Box flexWrap="wrap" gap="s">
        {invoice.access_key && (
          <>
            <Button variant="secondary" onClick={() => download.mutate('xml')}>
              XML
            </Button>
            <Button variant="secondary" onClick={() => download.mutate('pdf')}>
              DANFSe (PDF)
            </Button>
          </>
        )}
        {portal && invoice.subscription_id && (
          <Button variant="ghost" onClick={() => setAction('retry')}>
            Update future recipient
          </Button>
        )}
        {!portal &&
          !closed &&
          actions.map((value) => (
            <Button
              key={value}
              variant="ghost"
              onClick={() => setAction(value)}
            >
              {
                {
                  retry: 'Retry',
                  keep: 'Keep',
                  cancel: 'Cancel NFS-e',
                  replace: 'Replace',
                }[value]
              }
            </Button>
          ))}
      </Box>
      {action && (
        <Box
          as="form"
          data-sentry-block
          flexDirection="column"
          gap="m"
          onSubmit={(e) => {
            e.preventDefault()
            resolve.mutate(new FormData(e.currentTarget))
          }}
        >
          {portal && (
            <Text>
              Changes apply only to future invoices for this subscription.
            </Text>
          )}
          {!portal &&
            (action === 'replace' ||
              (action === 'retry' && invoice.replaces_id)) && (
              <Text>
                A replacement must use the same CPF or CNPJ as the original
                NFS-e.
              </Text>
            )}
          {(action === 'replace' || action === 'retry') && (
            <>
              <Input
                name="name"
                className="ph-no-capture"
                placeholder="Recipient legal name"
                required={!!portal || action === 'replace'}
              />
              <Input
                name="tax_id"
                className="ph-no-capture"
                placeholder="Recipient CPF or CNPJ"
                required={!!portal || action === 'replace'}
              />
            </>
          )}
          {!portal && (
            <Input
              name="reason"
              placeholder="Reason for this fiscal action"
              minLength={15}
              required
            />
          )}
          <Box gap="s">
            <Button type="submit" disabled={resolve.isPending}>
              {portal ? 'Save recipient' : `Confirm: ${action}`}
            </Button>
            <Button
              type="button"
              variant="secondary"
              onClick={() => setAction(undefined)}
            >
              Back
            </Button>
          </Box>
        </Box>
      )}
      {(resolve.isError || download.isError) && (
        <Alert
          variant="danger"
          title={
            resolve.error instanceof ClientResponseError
              ? extractApiErrorMessage({ detail: resolve.error.error.detail })
              : 'Could not complete this action. Check the details and your permissions.'
          }
        />
      )}
      {portal && resolve.isSuccess && <Text>Future recipient updated.</Text>}
    </Box>
  )
}
