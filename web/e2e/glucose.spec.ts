import { expect } from '@playwright/test'
import { addPerson, checkPage, pagesOf, setUp, test } from './server'

test('home glucose: manual entry, confirmed import and doctor report', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  const base = await pagesOf(page, 'Alex Sample')
  await page.goto(`${base}/results/glucose`)
  await expect(page.getByRole('heading', { name: 'Home blood glucose' })).toBeVisible()

  await page.getByLabel('Time (optional)').fill('07:30')
  await page.getByLabel('Measurement context').selectOption('fasting')
  await page.getByLabel('Value', { exact: true }).fill('5.5')
  await page.getByLabel('Unit', { exact: true }).selectOption('mmol/l')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Reading saved.')).toBeVisible()
  await expect(page.getByText('1 meter reading is kept separately from laboratory results.')).toBeVisible()
  await expect(page.getByText(/Home blood glucose, fasting/).first()).toBeVisible()
  await checkPage(page)

  const day = new Date().toISOString().slice(0, 10)
  await page.getByTestId('glucose').setInputFiles({
    name: 'meter.csv', mimeType: 'text/csv',
    buffer: Buffer.from(`Date,Time,Context,Value,Unit\n${day},08:00,after_meal,120,mg/dl\n`),
  })
  await expect(page.getByText(/1 reading, .* to .*/)).toBeVisible()
  await page.getByRole('button', { name: 'Save 1 reading' }).click()
  await expect(page.getByText('1 reading saved.')).toBeVisible()
  await expect(page.getByText('2 meter readings are kept separately from laboratory results.')).toBeVisible()
  await expect(page.getByText(/Home blood glucose, after a meal/).first()).toBeVisible()

  await page.goto(`${base}/doctor`)
  await expect(page.getByRole('heading', { name: 'Report for your doctor' })).toBeVisible()
  await expect(page.getByText('Home blood glucose, measured with a meter')).toBeVisible()
  await expect(page.getByText(/Home blood glucose, fasting/).first()).toBeVisible()
  await expect(page.getByText(/Home blood glucose, after a meal/).first()).toBeVisible()
})
