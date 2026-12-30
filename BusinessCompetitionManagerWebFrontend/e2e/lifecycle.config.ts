import { defineConfig } from '@playwright/test'

export default defineConfig({
  testMatch: 'lifecycle.spec.ts',
  workers: 1,
  timeout: 100_000,
  expect: { timeout: 12_000 },
  use: {
    baseURL: process.env.GIPFEL_E2E_ORIGIN,
    headless: true,
    viewport: { width: 1440, height: 960 },
    actionTimeout: 12_000,
  },
})
