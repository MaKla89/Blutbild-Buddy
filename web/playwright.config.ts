import { defineConfig } from '@playwright/test'

// Every test starts its own server with an empty data folder, see e2e/server.ts.
export default defineConfig({
  testDir: 'e2e',
  outputDir: '../.e2e',
  timeout: 60_000,
  fullyParallel: true,
  workers: 3,
  reporter: 'list',
  use: { trace: 'off', locale: 'en-GB', colorScheme: 'dark' },
})
