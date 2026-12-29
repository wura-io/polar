import { createPolarCore } from '@wura-io/polar-sdk/2026-10'

export const polarSDK = createPolarCore({
  accessToken: process.env['POLAR_ACCESS_TOKEN'] as string,
  baseUrl: process.env['POLAR_API_URL'] as string,
})
