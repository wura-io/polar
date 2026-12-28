import { SalesSummary } from './SalesSummary'
import { Tile } from './Tile'

export const FinanceTile = ({ loading }: { loading?: boolean }) => (
  <Tile href="/finance">
    <SalesSummary loading={loading} />
  </Tile>
)
