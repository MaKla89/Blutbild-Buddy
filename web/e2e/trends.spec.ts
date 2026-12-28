import { devices, expect } from '@playwright/test'
import { checkPage, demo, signIn } from './server'

demo('old addresses of the trends still work', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  for (const [old, now] of [
    ['results/trends', 'trends'],
    ['results/trends/ldl_cholesterol', 'trends/marker/ldl_cholesterol'],
    ['results/trends/systolic', 'trends/pressure'],
    ['results/trends/glucose_home_fasting', 'trends/glucose/fasting'],
  ]) {
    await page.goto(`${base}/${old}`)
    await expect(page).toHaveURL(new RegExp(`${base}/${now}$`))
    await expect(page.getByRole('heading', { level: 1, name: 'Trends' }).first()).toBeAttached()
  }
  // A name nobody knows may contain anything.
  const name = 'Invented 50% a/b'
  expect((await page.request.post(`/api/people/${base.split('/')[2]}/results`, {
    headers: { 'x-blutbild-buddy': '1' },
    data: { marker_id: null, name, value: '4', unit: 'U/l', range: '1-9', date: '2026-01-05', confirmed: true },
  })).ok()).toBe(true)
  await page.goto(`${base}/trends`)
  await page.getByRole('link', { name: /^Invented 50% a\/b/ }).click()
  await expect(page.getByRole('link', { name: /^Invented 50% a\/b/ })).toHaveAttribute('aria-current', 'true')
  const key = encodeURIComponent(`:${name.toLowerCase()}`)
  await page.goto(`${base}/results/trends/${key}`)
  await expect(page.getByRole('link', { name: /^Invented 50% a\/b/ })).toHaveAttribute('aria-current', 'true')
})

demo('the menu on a phone: trends below, the assistant above, the theme in the settings', async ({ open }) => {
  const { defaultBrowserType: _, ...phone } = devices['iPhone SE']
  const page = await open({ ...phone, colorScheme: 'light' })
  await signIn(page)
  const menu = page.getByRole('navigation', { name: 'Main' })
  await expect(menu.getByRole('link')).toHaveText(['Overview', 'Trends', 'Risks', 'Results', 'Reports'])
  await menu.getByRole('link', { name: 'Trends' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Trends' })).toBeVisible()
  await page.getByRole('banner').getByRole('link', { name: 'Assistant' }).click()
  await expect(page).toHaveURL(/\/assistant$/)
  await page.getByRole('link', { name: 'Settings' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.getByRole('button', { name: 'Switch between dark and light theme' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await checkPage(page)
})
