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
  await expect(page.getByText(/Fasting\s*5.5 mmol\/l/)).toBeVisible()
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
  await expect(page.getByText(/After a meal\s*120 mg\/dl/)).toBeVisible()

  await page.goto(`${base}/doctor`)
  await expect(page.getByRole('heading', { name: 'Report for your doctor' })).toBeVisible()
  // Nothing is flagged, so the report only says that they are left out.
  await expect(page.getByText('Saved, but left out here: blood glucose at home.')).toBeVisible()
  await expect(page.getByText('Home blood glucose, measured with a meter')).toBeHidden()
  await page.getByRole('checkbox', { name: 'Home blood glucose averages' }).check()
  await expect(page.getByText('Home blood glucose, measured with a meter')).toBeVisible()
  await expect(page.getByText(/Home blood glucose, fasting/).first()).toBeVisible()
  await expect(page.getByText(/Home blood glucose, after a meal/).first()).toBeVisible()
})

test('home glucose: the preview shows what is saved, targets count at once, low readings stand out', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  const base = await pagesOf(page, 'Alex Sample')
  await page.goto(`${base}/results/glucose`)
  const file = (name: string, text: string) => ({ name, mimeType: 'text/csv', buffer: Buffer.from(text) })

  await page.getByTestId('glucose').setInputFiles(file('no-unit.csv', 'Date,Value\n2026-03-05,110\n'))
  await expect(page.getByText('1 row is left out')).toBeVisible()
  await page.getByLabel('Unit if the file does not say').selectOption('mg/dl')
  await expect(page.getByRole('button', { name: 'Save 1 reading' })).toBeEnabled()

  await page.getByTestId('glucose').setInputFiles(file('order.csv', 'Date,Value,Unit\n03/04/2026,110,mg/dl\n'))
  await expect(page.getByText('1 reading, 3 April 2026 to 3 April 2026.')).toBeVisible()
  await page.getByLabel('What does 03/04 mean in this file?').selectOption('month')
  await expect(page.getByText('1 reading, 4 March 2026 to 4 March 2026.')).toBeVisible()
  await page.getByRole('button', { name: 'Save 1 reading' }).click()
  await expect(page.getByText('1 reading saved.')).toBeVisible()
  await page.getByText('All single readings (1)').click()
  await expect(page.getByText('04/03/2026 · At a random time')).toBeVisible()

  const add = async (value: string) => {
    await page.getByLabel('Value', { exact: true }).fill(value)
    await page.getByLabel('Unit', { exact: true }).first().selectOption('mg/dl')
    await page.getByRole('button', { name: 'Save', exact: true }).click()
  }
  await add('140')
  // The list starts again, so that the new reading is in it.
  await page.getByText('All single readings (2)').click()
  await expect(page.getByText('140 mg/dl', { exact: true })).toBeVisible()

  // The new reading leads straight to its course, where the target is as well.
  await page.locator('form').getByRole('link', { name: 'See the trend' }).click()
  await expect(page).toHaveURL(/trends\/glucose\/fasting$/)
  const target = page.locator('details').filter({ has: page.locator('summary', { hasText: /^Fasting$/ }) })
  await target.locator('summary').click()
  await target.getByLabel('Range').fill('70-130')
  await target.getByRole('button', { name: 'Save target' }).click()
  await expect(page.getByText('Above range')).toBeVisible()
  await target.getByLabel('Range').fill('70-150')
  await target.getByRole('button', { name: 'Save target' }).click()
  await expect(page.getByText('In range', { exact: true })).toBeVisible()

  await page.getByRole('link', { name: 'Single readings and import' }).click()
  await add('45')
  await expect(page.getByText('All single readings (3)')).toBeVisible()
  await page.goto(`${base}/risks`)
  await expect(page.getByRole('heading', { name: 'Low blood glucose readings at home' })).toBeVisible()
  await expect(page.getByText(/1 reading in the last 30 days went below the limit for low blood sugar, the newest with 45 mg\/dl/)).toBeVisible()
  await page.getByRole('link', { name: 'Open home blood glucose' }).click()
  await expect(page).toHaveURL(/trends\/glucose\/fasting$/)
  await expect(page.getByRole('img', { name: /^Chart of the home blood glucose, fasting/ })).toContainText('Low: below 70')
  await expect(page.getByText('Red points are single readings beyond a limit.')).toBeVisible()
  await checkPage(page)
  await page.goto(`${base}/doctor`)
  await expect(page.getByText(/1 low reading in the last 30 days, the newest 45 mg\/dl/)).toBeVisible()
  await expect(page.getByText('Home blood glucose, measured with a meter')).toBeVisible()
  await page.getByRole('checkbox', { name: 'Low blood glucose readings at home' }).click()
  await expect(page.getByText('Home blood glucose, measured with a meter')).toBeHidden()
  // A point that was left out is not named as a missing part either.
  await expect(page.getByText(/left out here.*blood glucose/)).toBeHidden()
})

test('home glucose: laboratory values stand beside it, and the average is compared with the HbA1c', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  const base = await pagesOf(page, 'Alex Sample')
  const day = (ago: number) => new Date(Date.now() - ago * 86_400_000).toISOString().slice(0, 10)
  const post = async (path: string, body: object) => expect((await page.request.post(
    `/api/people/${base.split('/')[2]}/${path}`, { headers: { 'x-blutbild-buddy': '1' }, ...body })).ok()).toBe(true)
  const lab = (marker_id: string, value: string, unit: string, ago: number) => post('results', {
    data: { marker_id, name: '', value, unit, range: '', date: day(ago), confirmed: true } })
  const rows = Array.from({ length: 14 }, (_, index) => index + 5).flatMap((ago) => [
    `${day(ago)},07:00,fasting,${100 + (ago % 5)},mg/dl`, `${day(ago)},13:00,after_meal,${120 + (ago % 7)},mg/dl`])
  await post('glucose/import?name=meter.csv', { data: Buffer.from(['Date,Time,Context,Value,Unit', ...rows].join('\n')) })
  await lab('glucose_fasting', '5.2', 'mmol/l', 4)
  await lab('glucose', '141', 'mg/dl', 4)
  await lab('hba1c', '8.0', '%', 4)

  await page.goto(`${base}/trends/glucose/fasting`)
  const chart = page.getByRole('img', { name: /^Chart of the home blood glucose, fasting/ })
  await expect(chart.locator('[data-lab]')).toHaveCount(1)
  await expect(page.getByText('Fasting glucose from the laboratory. It is not part of the averages.')).toBeVisible()
  // The newest point is the one of the laboratory.
  await chart.focus()
  await page.keyboard.press('ArrowRight')
  await expect(page.getByRole('status').filter({ hasText: 'Laboratory value' })).toContainText('93.7 mg/dl')
  await expect(page.getByText('The readings are lower than the HbA1c suggests.')).toBeVisible()
  await page.getByText('All 14 values as a table').click()
  await expect(page.getByRole('table', { name: 'Laboratory values in the chart' })).toContainText('93.7')
  await checkPage(page)

  await page.getByRole('link', { name: /^After a meal/ }).click()
  await expect(page.getByText(/laboratory, not fasting\. It is not part/)).toBeVisible()
  await page.getByRole('link', { name: 'Open HbA1c' }).click()
  await expect(page).toHaveURL(/trends\/marker\/hba1c$/)
})

test('preferred units: HbA1c in mmol/mol, blood glucose in mg/dl, and the average that belongs to it', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  const base = await pagesOf(page, 'Alex Sample')
  const day = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10)
  const add = async (path: string, data: object) => expect((await page.request.post(
    `/api/people/${base.split('/')[2]}/${path}`, { headers: { 'x-blutbild-buddy': '1' }, data })).ok()).toBe(true)
  await add('results', { marker_id: 'hba1c', name: '', value: '6.5', unit: '%', range: '4-5.6', date: day, confirmed: true })
  await add('glucose', { day, context: 'fasting', value: '7.0', unit: 'mmol/l' })

  await page.goto(`${base}/trends/marker/hba1c`)
  await expect(page.locator('dd')).toContainText('≈ 7.77 mmol/l')
  await page.getByLabel('Preferred unit for all blood glucose values').selectOption('mg/dl')
  await expect(page.locator('dd')).toContainText('≈ 140 mg/dl')
  await page.getByLabel('Preferred unit', { exact: true }).selectOption('mmol/mol')
  await expect(page.getByRole('img', { name: /^Chart of HbA1c.* Newest value 48 mmol\/mol/ })).toBeVisible()
  await expect(page.getByText('Estimated average for an HbA1c of 48 mmol/mol')).toBeVisible()
  await page.getByText('The value as a table').click()
  await expect(page.getByRole('cell', { name: '48 mmol/mol from 6.5 %' })).toBeVisible()
  await checkPage(page)

  await page.goto(`${base}/trends/glucose/fasting`)
  await expect(page.getByLabel('Preferred unit for all blood glucose values')).toHaveValue('mg/dl')
  await expect(page.getByText('126 mg/dl').first()).toBeVisible()
  await checkPage(page)

  // A correction is about what was printed.
  await page.goto(`${base}/results`)
  await page.getByRole('button', { name: /^HbA1c, .*48 mmol\/mol/ }).click()
  await expect(page.getByText('Shown to you as 48 mmol/mol.')).toBeVisible()
  await expect(page.getByLabel('Value', { exact: true })).toHaveValue('6.5')
  await expect(page.getByLabel('Unit', { exact: true }).first()).toHaveValue('%')
  await page.goto(`${base}/doctor`)
  await expect(page.getByText('Some values were converted into another unit')).toBeVisible()
})
