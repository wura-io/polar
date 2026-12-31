import { useProducts } from '@/hooks/queries/products'
import { schemas } from '@polar-sh/client'
import { Alert, Button, Text } from '@polar-sh/orbit'
import { Box } from '@polar-sh/orbit/Box'
import { useState } from 'react'
import { ServiceProfile } from './ServiceProfile'

type Config = schemas['FiscalConfiguration']
export function CoveredProducts({
  id,
  config,
  update,
}: {
  id: string
  config: Config
  update: (patch: Partial<Config>) => void
}) {
  const [page, setPage] = useState(1)
  const products = useProducts(id, { limit: 25, page })
  const selected = Object.keys(config.products)
  return (
    <>
      {' '}
      <Text variant="heading-xs">Covered products ({selected.length})</Text>
      {products.isError && (
        <Alert variant="danger" title="Unable to load products" />
      )}
      {products.data?.items.map((product) => {
        const id = product.id
        const override = config.products[id]
        const profile = override ?? config.default_profile
        return (
          <Box
            key={id}
            flexDirection="column"
            gap="m"
            borderTopWidth={1}
            borderColor="border-primary"
            borderStyle="solid"
            paddingTop="m"
          >
            <Box as="label">
              <input
                type="checkbox"
                checked={selected.includes(id)}
                onChange={(e) => {
                  const next = { ...config.products }
                  if (e.target.checked) next[id] = null
                  else delete next[id]
                  update({ products: next })
                }}
              />{' '}
              {product.name}
            </Box>
            {selected.includes(id) && (
              <>
                <Text variant="caption">
                  {profile.national_code} / {profile.description} / IBGE{' '}
                  {profile.municipality}
                </Text>
                <Box as="label">
                  <input
                    type="checkbox"
                    checked={!!override}
                    onChange={(e) =>
                      update({
                        products: {
                          ...config.products,
                          [id]: e.target.checked ? profile : null,
                        },
                      })
                    }
                  />{' '}
                  Override default
                </Box>
                {override && (
                  <ServiceProfile
                    value={override}
                    enabled={config.enabled}
                    change={(value) =>
                      update({
                        products: { ...config.products, [id]: value },
                      })
                    }
                  />
                )}
              </>
            )}
          </Box>
        )
      })}
      {(products.data?.pagination.max_page ?? 0) > 1 && (
        <Box gap="m">
          <Button
            variant="secondary"
            type="button"
            disabled={page === 1}
            onClick={() => setPage(page - 1)}
          >
            Previous
          </Button>
          <Button
            variant="secondary"
            type="button"
            disabled={page === products.data?.pagination.max_page}
            onClick={() => setPage(page + 1)}
          >
            Next
          </Button>
        </Box>
      )}
      {!selected.length && <Text>Select at least one service product.</Text>}
    </>
  )
}
