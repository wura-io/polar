'use client'

import { api } from '@/utils/client'
import { Client, schemas, unwrap } from '@polar-sh/client'
import { Alert, Button, Input, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { InvoiceActions } from './InvoiceActions'

const states: Record<schemas['FiscalStatus'], string> = {
  pending: 'Pending',
  processing: 'Processing',
  reconciling: 'Checking with Sefin',
  rejected: 'Rejected',
  authorized: 'Authorized',
  canceled: 'Canceled',
  replaced: 'Replaced',
}
const reasons: Record<string, string> = {
  adjustment: 'Review the prorated service amount before issuing.',
  refund: 'Review this refund. A refund does not cancel an NFS-e.',
  chargeback: 'A payment dispute requires fiscal review.',
  subscription_canceled:
    'The subscription ended. Review the service already delivered.',
  missing_recipient: 'Enter the service recipient to retry.',
  missing_simples_rate:
    'Set the total Simples Nacional rate in Fiscal settings, then retry.',
  E0063:
    'Keep the original recipient CPF or CNPJ, tax date and service amount.',
  invalid_dps: 'Check the service classification and DPS fields.',
  dps_collision:
    'The reserved DPS belongs to another operation. Do not retransmit.',
  replacement_pending: 'Waiting for the replacement invoice.',
  invalid_certificate: 'Check or replace the A1 in Fiscal settings.',
  reconcile:
    'Sefin did not confirm the result. Polar checks the same DPS before retrying.',
  simulation_rejected:
    'Sandbox rejection. Change the simulation scenario and retry.',
  disabled: 'Enable automatic issuance again before retrying.',
  void: 'The order was voided. Review whether the service was delivered.',
}
const currency = new Intl.NumberFormat('pt-BR', {
  style: 'currency',
  currency: 'BRL',
})

export function Invoices({
  organization,
  orderId,
  portal,
}: {
  organization?: schemas['Organization']
  orderId?: string
  portal?: Client
}) {
  const [page, setPage] = useState(1)
  const [status, setStatus] = useState<schemas['FiscalStatus']>()
  const [date, setDate] = useState('')
  const query = {
    page,
    order_id: orderId,
    status,
    competence: date || undefined,
  }
  const invoices = useQuery<
    | schemas['ListResource_FiscalInvoice_']
    | schemas['ListResource_CustomerFiscalInvoice_']
  >({
    queryKey: ['fiscal-invoices', organization?.id, organization?.slug, query],
    queryFn: () =>
      portal
        ? unwrap(
            portal.GET('/v1/customer-portal/fiscal/', { params: { query } }),
          )
        : unwrap(
            api.GET('/v1/fiscal/', {
              params: {
                query: { ...query, organization_id: organization?.id },
              },
            }),
          ),
    refetchInterval: (state) =>
      state.state.data?.items.some((doc) =>
        ['processing', 'reconciling', 'pending'].includes(doc.status),
      )
        ? 15000
        : false,
  })
  if (invoices.isError)
    return <Alert variant="danger" title="Could not load NFS-e" />
  if (orderId && !invoices.data?.items.length) return null
  return (
    <Box flexDirection="column" gap="xl">
      {!orderId && (
        <Box gap="l" alignItems="center" flexWrap="wrap">
          <select
            aria-label="Invoice status"
            value={status ?? ''}
            onChange={(e) => {
              setPage(1)
              setStatus(
                (e.target.value as schemas['FiscalStatus']) || undefined,
              )
            }}
          >
            <option value="">All statuses</option>
            {Object.entries(states).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <Box as="label" display="flex" gap="s" alignItems="center">
            Competence{' '}
            <Input
              type="date"
              value={date}
              onChange={(e) => {
                setPage(1)
                setDate(e.target.value)
              }}
            />
          </Box>
        </Box>
      )}
      {invoices.isPending && <Text>Loading invoices...</Text>}
      {invoices.data?.items.length === 0 && (
        <Text>No service invoices found.</Text>
      )}
      {invoices.data?.items.map((doc) => {
        const issue =
          'review' in doc ? doc.review || doc.history.at(-1)?.event : undefined
        return (
          <Box
            key={doc.id}
            flexDirection="column"
            gap="m"
            borderWidth={1}
            borderStyle="solid"
            borderColor="border-primary"
            borderRadius="l"
            padding="xl"
          >
            <Box justifyContent="between" flexWrap="wrap" gap="s">
              <Text variant="heading-xs">
                NFS-e {doc.number} / {states[doc.status]}
              </Text>
              <Text>{currency.format(doc.amount / 100)}</Text>
            </Box>
            {doc.environment !== 'production' && <Text>SEM VALOR FISCAL</Text>}
            <Text>
              {doc.competence} /{' '}
              {doc.recipient_name || 'Missing service recipient'}
            </Text>
            {!orderId && <Text variant="caption">Order {doc.order_id}</Text>}
            {doc.subscription_id && (
              <Text variant="caption">Subscription {doc.subscription_id}</Text>
            )}
            {doc.access_key && (
              <Box overflow="auto">
                <Text variant="caption">Key: {doc.access_key}</Text>
              </Box>
            )}
            {!portal &&
              issue &&
              'review' in doc &&
              (doc.review || reasons[issue]) && (
                <Alert
                  variant="warning"
                  title={
                    doc.status === 'reconciling' && doc.review
                      ? 'Verify the original DPS with Sefin before making any corrections.'
                      : reasons[issue] || `Fiscal review: ${issue}`
                  }
                />
              )}
            {!portal && 'history' in doc && (
              <details>
                <summary>History</summary>
                {doc.history.map((entry) => (
                  <Box key={entry.at}>
                    <Text variant="caption">
                      {entry.at} / {entry.event}
                    </Text>
                  </Box>
                ))}
              </details>
            )}
            <InvoiceActions
              invoice={doc}
              portal={portal}
              organizationId={organization?.id}
            />
          </Box>
        )
      })}
      {(invoices.data?.pagination.max_page ?? 0) > 1 && (
        <Box gap="s">
          <Button
            variant="secondary"
            disabled={page === 1}
            onClick={() => setPage(page - 1)}
          >
            Previous
          </Button>
          <Button
            variant="secondary"
            disabled={page === invoices.data?.pagination.max_page}
            onClick={() => setPage(page + 1)}
          >
            Next
          </Button>
        </Box>
      )}
    </Box>
  )
}
