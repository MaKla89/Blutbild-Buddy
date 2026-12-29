import { expect } from '@playwright/test'
import { checkPage, demo, signIn } from './server'

demo('blood pressure interpretations use the existing text cards', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/trends/pressure`)

  const meaning = page.locator('section', { has: page.getByRole('heading', { level: 2, name: 'What the results mean', exact: true }) })
  await expect(meaning).toBeVisible()
  for (const name of ['Upper blood pressure (systolic)', 'Lower blood pressure (diastolic)', 'Resting pulse']) {
    await expect(meaning.getByRole('heading', { name, exact: true })).toBeVisible()
    await expect(meaning.getByRole('button', { name: `Update: ${name}`, exact: true })).toBeVisible()
  }
  // The measurements come first.
  await expect(page.getByRole('heading', { level: 2 }).filter({ hasText: /^(Course|What the results mean)$/ }))
    .toHaveText(['Course', 'What the results mean'])
  await checkPage(page)
})

demo('the chart shows the ranges of both values apart', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/trends/pressure`)
  const chart = page.getByRole('img', { name: /^Chart of the blood pressure/ })
  await chart.focus()
  // The newest day has one reading, the day before has two.
  await page.keyboard.press('ArrowLeft')
  const tip = page.getByRole('status').filter({ hasText: 'mmHg' })
  await expect(tip).toContainText(/Upper \d+–\d+/)
  await expect(tip).toContainText(/Lower \d+–\d+/)
  await expect(page.getByText('separately for the upper and the lower value')).toBeVisible()
})
