import { devices, expect } from '@playwright/test'
import { addPerson, checkPage, demo, pagesOf, setUp, signIn, test } from './server'

demo('a new page starts at its top, and going back returns to the old place', async ({ open }) => {
  const { defaultBrowserType: _, ...phone } = devices['iPhone SE']
  const page = await open(phone)
  const base = await signIn(page)
  const place = () => page.evaluate(() => Math.round(scrollY))
  await page.goto(`${base}/trends`)
  // On a phone nothing is open yet, so nothing looks chosen.
  await expect(page.getByRole('link', { name: /^INR/ })).toBeVisible()
  await expect(page.locator('main [aria-current=true]')).toHaveCount(0)
  await page.getByRole('link', { name: /^Vitamin B12/ }).scrollIntoViewIfNeeded()
  const before = await place()
  expect(before).toBeGreaterThan(300)
  await page.getByRole('link', { name: /^Vitamin B12/ }).click()
  await expect(page).toHaveURL(/vitamin_b12$/)
  await expect.poll(place).toBe(0)
  await page.getByRole('link', { name: 'Back to all markers' }).click()
  await expect.poll(place).toBe(before)

  // The same with the button of the browser, and on another screen.
  await page.goto(`${base}/trends/pressure`)
  await expect(page.getByRole('heading', { name: 'What the results mean' })).toBeVisible()
  await page.evaluate(() => scrollTo(0, 900))
  await expect.poll(place).toBe(900)
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Risks' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toContainText('to look at')
  await expect.poll(place).toBe(0)
  await page.goBack()
  await expect.poll(place).toBe(900)
})

demo('the next steps lead to what is waiting', async ({ open }) => {
  const page = await open()
  await signIn(page)
  const steps = page.getByRole('region', { name: 'Next steps' })
  await expect(steps.getByRole('link')).toHaveText(['1 report to review', /risks to look at/])
  await steps.getByRole('link').first().click()
  await expect(page).toHaveURL(/\/reports\/\w+$/)
  // It says why the review cannot be finished yet.
  await expect(page.getByText('You can finish as soon as all questions are answered.')).toBeVisible()
})

test('blood pressure: a single reading typed in', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  const base = await pagesOf(page, 'Alex Sample')
  await page.goto(`${base}/trends/pressure`)
  await page.getByRole('link', { name: 'Enter or import readings' }).click()
  const upper = page.getByLabel('Upper value (systolic)')
  const lower = page.getByLabel('Lower value (diastolic)')
  const save = page.getByRole('button', { name: 'Save', exact: true })
  await page.getByLabel('Part of the day').selectOption('morning')
  await upper.fill('80')
  await lower.fill('120')
  await save.click()
  await expect(page.getByRole('alert').filter({ hasText: /./ })).toBeVisible()
  await upper.fill('128')
  await lower.fill('82')
  await page.getByLabel('Pulse (optional)').fill('64')
  await save.click()
  await expect(page.getByText('Reading saved.')).toBeVisible()
  await expect(upper).toHaveValue('')
  await page.getByText('All single readings (1)').click()
  const row = page.getByRole('listitem').filter({ hasText: '128/82' })
  await expect(row).toContainText('64')
  await expect(row).toContainText('morning')

  // With a time, the part of the day is known. The same reading is only saved once.
  await page.getByLabel('Time (optional)').fill('19:30')
  await expect(page.getByLabel('Part of the day')).toHaveCount(0)
  for (const _ of [1, 2]) {
    await upper.fill('131')
    await lower.fill('84')
    await save.click()
    await expect(save).toBeEnabled()
  }
  await expect(page.getByRole('alert').filter({ hasText: /./ })).toBeVisible()
  await expect(page.getByText('All single readings (2)')).toBeVisible()
  await checkPage(page)

  // Only the unit is missing, so nobody is asked about the columns.
  await page.goto(`${base}/results/weight`)
  await page.getByTestId('weight').setInputFiles({
    name: 'scale.csv', mimeType: 'text/csv', buffer: Buffer.from('Date,Weight\n2026-01-02,82\n'),
  })
  await expect(page.getByText('The file does not say the unit. Please choose it below.')).toBeVisible()
  await expect(page.getByText('The app does not know all headings')).toHaveCount(0)
  await page.getByLabel('Unit if the file does not say').selectOption('kg')
  await expect(page.getByRole('button', { name: 'Save 1 reading' })).toBeEnabled()
})
