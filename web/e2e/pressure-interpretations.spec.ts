import { expect } from '@playwright/test'
import { checkPage, demo, signIn } from './server'

demo('blood pressure interpretations use the existing text cards', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/results/pressure`)

  await expect(page.getByRole('heading', { name: 'What the results mean', exact: true })).toBeVisible()
  for (const name of ['Upper blood pressure (systolic)', 'Lower blood pressure (diastolic)', 'Resting pulse']) {
    await expect(page.getByRole('heading', { name, exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: `Update: ${name}`, exact: true })).toBeVisible()
  }
  // The measurements come first.
  await expect(page.getByRole('heading', { level: 2 }).filter({ hasText: /^(Course|What the results mean)$/ }))
    .toHaveText(['Course', 'What the results mean'])
  await checkPage(page)
})
