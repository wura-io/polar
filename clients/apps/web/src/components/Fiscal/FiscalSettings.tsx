'use client'

import { extractApiErrorMessage } from '@/utils/api/errors'
import { api } from '@/utils/client'
import { isSandboxRoute } from '@/utils/dashboardEnvironment'
import { ClientResponseError, schemas, unwrap } from '@polar-sh/client'
import { Alert, Button, Grid, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { CredentialField as Field } from '../Settings/PaymentProviderForm'
import { CertificateForm } from './CertificateForm'
import { CoveredProducts } from './CoveredProducts'
import { ServiceProfile } from './ServiceProfile'

type Config = schemas['FiscalConfiguration']
const endpoint = '/v1/organizations/{id}/fiscal/'

export default function FiscalSettings({
  organization,
}: {
  organization: schemas['Organization']
}) {
  const id = organization.id
  const settings = useQuery({
    queryKey: ['fiscal-settings', id, isSandboxRoute(organization.slug)],
    queryFn: () => unwrap(api.GET(endpoint, { params: { path: { id } } })),
  })
  const [draft, setDraft] = useState<Config>()
  const save = useMutation({
    mutationFn: (body: Config) =>
      unwrap(api.PUT(endpoint, { params: { path: { id } }, body })),
    onSuccess: async () => {
      await settings.refetch()
      setDraft(undefined)
    },
  })
  if (settings.isError)
    return <Alert variant="danger" title="Could not load fiscal settings" />
  if (!settings.data) return <Text>Loading fiscal settings...</Text>
  const { configuration, sandbox, next_number, expires_at } = settings.data
  const config: Config = draft ??
    configuration ?? {
      environment: sandbox ? 'simulation' : 'production',
      enabled: false,
      series: 1,
      first_number: 1,
      starts_on: '',
      issuer: {
        size: 'ME',
        name: '',
        tax_id: '',
        municipality: '',
        postal_code: '',
        street: '',
        number: '',
        neighborhood: '',
      },
      default_profile: {
        service: 'continuous',
        description: '',
        municipality: '',
        national_code: '',
        iss_withheld: false,
      },
      products: {},
      simulation: 'authorize',
    }
  const update = (patch: Partial<Config>) => setDraft({ ...config, ...patch })
  const issuer = config.issuer
  const selected = Object.keys(config.products)
  return (
    <Box flexDirection="column" gap="2xl">
      <Alert
        variant="info"
        title={`Automatic NFS-e ${configuration?.enabled ? 'enabled' : 'off'}`}
        description="Simples Nacional only. Check service classification and municipal rules before enabling. Disabling automation does not waive your tax obligations."
      />
      {configuration && configuration.environment !== 'simulation' && (
        <CertificateForm
          id={id}
          expires={expires_at}
          audit={settings.data.audit}
          refresh={() => void settings.refetch()}
        />
      )}
      <Box
        as="form"
        flexDirection="column"
        gap="xl"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(config)
        }}
      >
        <Text variant="heading-xs">Issuer / Simples Nacional</Text>
        {sandbox && (
          <Box as="label">
            <input
              type="checkbox"
              disabled={!!configuration}
              checked={config.environment === 'restricted'}
              onChange={(e) =>
                update({
                  environment: e.target.checked ? 'restricted' : 'simulation',
                  simulation: 'authorize',
                })
              }
            />{' '}
            Use Produção Restrita with an A1 instead of simulation
          </Box>
        )}
        {config.environment === 'simulation' && (
          <Box as="label">
            SEM VALOR FISCAL / Scenario{' '}
            <select
              value={config.simulation}
              onChange={(e) =>
                update({ simulation: e.target.value as Config['simulation'] })
              }
            >
              {[
                'authorize',
                'reject',
                'expired',
                'unavailable',
                'timeout',
                'duplicate',
              ].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </Box>
        )}
        <Grid templateColumns={{ base: '1fr', md: '1fr 1fr' }} gap="l">
          <Box as="label">
            Company size{' '}
            <select
              value={issuer.size}
              onChange={(e) =>
                update({
                  issuer: {
                    ...issuer,
                    size: e.target.value === 'ME' ? 'ME' : 'EPP',
                  },
                })
              }
            >
              <option>ME</option>
              <option>EPP</option>
            </select>
          </Box>
          {(
            [
              ['tax_id', 'CNPJ'],
              ['name', 'Legal name'],
              ['registration', 'Municipal registration (if applicable)'],
              ['municipality', 'Municipality (IBGE)'],
              ['postal_code', 'CEP'],
              ['street', 'Street'],
              ['number', 'Number'],
              ['neighborhood', 'Neighborhood'],
            ] as const
          ).map(([key, label]) => (
            <Field
              key={key}
              label={label}
              required={key !== 'registration'}
              readOnly={key === 'tax_id' && !!configuration}
              value={issuer[key] ?? ''}
              onChange={(e) =>
                update({
                  issuer: {
                    ...issuer,
                    [key]:
                      e.target.value || (key === 'registration' ? null : ''),
                  },
                })
              }
            />
          ))}
          <Field
            label="DPS series"
            type="number"
            min={1}
            max={89999}
            required
            readOnly={!!configuration}
            value={config.series}
            onChange={(e) => update({ series: Number(e.target.value) })}
          />
          <Field
            label="Next DPS number"
            type="number"
            min={1}
            required
            readOnly={!!configuration}
            value={next_number ?? config.first_number}
            onChange={(e) => update({ first_number: Number(e.target.value) })}
          />
          <Field
            label="Start date (no backfill)"
            type="date"
            required
            value={config.starts_on}
            onChange={(e) => update({ starts_on: e.target.value })}
          />
        </Grid>
        <Text variant="caption" color="muted">
          Saving locks the CNPJ, environment and DPS sequence. Reserve a series
          not used by another issuer.
        </Text>
        <Text variant="heading-xs">Default service</Text>
        <ServiceProfile
          value={config.default_profile}
          enabled={config.enabled}
          change={(default_profile) => update({ default_profile })}
        />
        <CoveredProducts id={id} config={config} update={update} />
        {config.environment !== 'simulation' && !expires_at && (
          <Text>
            Save the issuer first, then register an A1 to enable issuance.
          </Text>
        )}
        <Box as="label">
          <input
            type="checkbox"
            checked={config.enabled}
            onChange={(e) => update({ enabled: e.target.checked })}
          />{' '}
          Enable automatic issuance
        </Box>
        {save.isError && (
          <Alert
            variant="danger"
            title={
              save.error instanceof ClientResponseError
                ? extractApiErrorMessage({ detail: save.error.error.detail })
                : 'Check issuer and service data.'
            }
          />
        )}
        {save.isSuccess && !draft && <Text>Settings saved.</Text>}
        <Button type="submit" disabled={save.isPending || !selected.length}>
          Save fiscal settings
        </Button>
      </Box>
    </Box>
  )
}
