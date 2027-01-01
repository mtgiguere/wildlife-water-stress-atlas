import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: '**/test_mapbox.spec.ts',
  timeout: 60000,         // 1 minute per test — static app, no server compute
  expect: {
    timeout: 30000,       // 30 seconds for assertions
  },
  fullyParallel: true,    // lets --shard split the tests; still one worker at a time
  workers: 1,
  reporter: process.env.CI ? 'list' : 'html',
  use: {
    baseURL: 'http://localhost:3000',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: {
    command: 'python -m http.server 3000',
    stderr: 'ignore', // one line per request
    cwd: './apps/mapbox',
    url: 'http://localhost:3000',
    reuseExistingServer: true,
    timeout: 30000,
  },
});
