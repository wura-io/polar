import { schemas } from '@polar-sh/client'
import { Grid, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { CredentialField as Field } from '../Settings/PaymentProviderForm'

type Profile = schemas['FiscalProfile']

export function ServiceProfile({
  value,
  change,
  enabled,
}: {
  value: Profile
  change: (value: Profile) => void
  enabled: boolean
}) {
  return (
    <Grid templateColumns={{ base: '1fr', md: '1fr 1fr' }} gap="l">
      <Field
        label="Service description"
        required
        value={value.description}
        onChange={(e) => change({ ...value, description: e.target.value })}
      />
      <Field
        label="Service municipality (IBGE)"
        required
        pattern="[0-9]{7}"
        value={value.municipality}
        onChange={(e) => change({ ...value, municipality: e.target.value })}
      />
      <Field
        label="National service code"
        required
        pattern="[0-9]{6}"
        value={value.national_code}
        onChange={(e) => change({ ...value, national_code: e.target.value })}
      />
      <Field
        label="Municipal code, if required"
        pattern="[0-9]{3}"
        value={value.municipal_code ?? ''}
        onChange={(e) =>
          change({ ...value, municipal_code: e.target.value || null })
        }
      />
      <Box as="label" display="flex" flexDirection="column" gap="s">
        <Text variant="caption">Contract classification</Text>
        <select
          value={value.service}
          onChange={(e) =>
            change({
              ...value,
              service:
                e.target.value === 'continuous' ? 'continuous' : 'on_delivery',
            })
          }
        >
          <option value="continuous">Continuous service</option>
          <option value="on_delivery">Delivered at purchase</option>
        </select>
      </Box>
      <Field
        label="Total Simples Nacional rate in basis points (100 = 1%)"
        type="number"
        min={0}
        max={9999}
        step={1}
        required={enabled}
        value={value.simples_rate_bps ?? ''}
        onChange={(e) =>
          change({
            ...value,
            simples_rate_bps: e.target.value ? Number(e.target.value) : null,
          })
        }
      />
      <Field
        label="ISS rate in basis points (200 = 2%)"
        type="number"
        min={200}
        max={500}
        value={value.iss_rate_bps ?? ''}
        onChange={(e) =>
          change({
            ...value,
            iss_rate_bps: e.target.value ? Number(e.target.value) : null,
          })
        }
      />
      <Box as="label">
        <input
          type="checkbox"
          checked={value.iss_withheld}
          onChange={(e) => change({ ...value, iss_withheld: e.target.checked })}
        />{' '}
        ISS withheld by recipient
      </Box>
      <Box as="label">
        <input
          type="checkbox"
          checked={!!value.ibs_cbs}
          onChange={(e) =>
            change({
              ...value,
              ibs_cbs: e.target.checked
                ? { operation: '', cst: '', classification: '' }
                : null,
            })
          }
        />{' '}
        Report IBS/CBS
      </Box>
      {value.ibs_cbs &&
        (['operation', 'cst', 'classification'] as const).map((field) => (
          <Field
            key={field}
            label={`IBS/CBS ${field}`}
            required
            pattern={field === 'cst' ? '[0-9]{3}' : '[0-9]{6}'}
            value={value.ibs_cbs?.[field]}
            onChange={(e) => {
              if (value.ibs_cbs)
                change({
                  ...value,
                  ibs_cbs: { ...value.ibs_cbs, [field]: e.target.value },
                })
            }}
          />
        ))}
    </Grid>
  )
}
