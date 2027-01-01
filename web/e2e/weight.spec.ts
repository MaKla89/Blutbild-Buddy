import { expect } from '@playwright/test'
import { addPerson, checkPage, pagesOf, setUp, test } from './server'

const day = (ago = 0) => new Date(Date.now() - ago * 86_400_000).toISOString().slice(0, 10)

test('home weight: manual entry, confirmed import, BMI and doctor report', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  const base = await pagesOf(page, 'Alex Sample')
  const id = base.split('/')[2]!
  await page.request.patch(`/api/people/${id}`, {
    headers: { 'x-blutbild-buddy': '1' }, data: { height_cm: 170 },
  })
  await page.goto(`${base}/results/weight`)
  await expect(page.getByRole('heading', { name: 'Weight at home' })).toBeVisible()

  await page.getByLabel('Time (optional)').fill('07:30')
  await page.getByLabel('Value', { exact: true }).fill('80')
  await page.getByLabel('Unit', { exact: true }).selectOption('kg')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Reading saved.')).toBeVisible()
  await expect(page.getByText('1 scale reading is kept separately from laboratory results.')).toBeVisible()
  await expect(page.getByText('BMI:').locator('..')).toContainText('27.7')
  await expect(page.getByText('BMI:').locator('..')).toContainText('overweight')

  await page.getByTestId('weight').setInputFiles({
    name: 'scale.csv', mimeType: 'text/csv',
    buffer: Buffer.from(`Date,Time,Weight (kg),Note\n${day(1)},08:00,82,old\n`),
  })
  await expect(page.getByText(/1 reading, .* to .*/)).toBeVisible()
  await page.getByRole('button', { name: 'Save 1 reading' }).click()
  await expect(page.getByText('1 reading saved.')).toBeVisible()
  await expect(page.getByText('2 scale readings are kept separately from laboratory results.')).toBeVisible()
  await checkPage(page)

  // Nothing is flagged, so the report only says that the weight is left out.
  await page.goto(`${base}/doctor`)
  await expect(page.getByText('Saved, but left out here: weight with BMI at home.')).toBeVisible()
  await expect(page.getByText('Weight and BMI, measured at home')).toBeHidden()
  await page.getByRole('checkbox', { name: 'Weight and BMI at home' }).check()
  await expect(page.getByText('Weight and BMI, measured at home')).toBeVisible()
  await expect(page.getByText('Saved, but left out here')).toBeHidden()
  await expect(page.getByText('BMI:', { exact: false }).first()).toContainText('27.7')

  await page.goto(`/settings/people/${id}`)
  await expect(page.getByLabel('Weight in kg')).toHaveCount(0)
  await page.getByRole('link', { name: 'Weight is entered under Results → Weight.' }).click()
  await expect(page).toHaveURL(/results\/weight$/)
})

test('home weight: pounds convert for BMI and fixed-rule risks stay outside body areas', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  const base = await pagesOf(page, 'Alex Sample')
  const id = base.split('/')[2]!
  await page.request.patch(`/api/people/${id}`, {
    headers: { 'x-blutbild-buddy': '1' }, data: { height_cm: 150 },
  })
  const response = await page.request.post(`/api/people/${id}/weight/import?name=scale.csv`, {
    headers: { 'x-blutbild-buddy': '1' },
    data: Buffer.from(['Date,Weight (kg)', `${day(210)},120`, `${day()},100`].join('\n')),
  })
  expect(response.ok()).toBe(true)
  await page.goto(`${base}/results/weight`)
  await page.getByLabel('Value', { exact: true }).fill('220')
  await page.getByLabel('Unit', { exact: true }).selectOption('lb')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Reading saved.')).toBeVisible()
  await expect(page.getByText('Newest reading:').locator('..')).toContainText('220 lb')
  await expect(page.getByText('BMI:').locator('..')).toContainText('44.4')

  // The course is under the trends, like that of the other home readings.
  await page.getByRole('link', { name: 'See the trend' }).first().click()
  await expect(page).toHaveURL(/trends\/weight$/)
  await expect(page.getByRole('img', { name: /Chart of the home weight/ })).toBeVisible()
  await page.getByLabel('Preferred unit').selectOption('kg')
  await expect(page.getByText('99.8', { exact: true })).toBeVisible()
  await checkPage(page)

  await page.goto(`${base}/risks`)
  await expect(page.getByText('BMI in the obesity range', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('Weight loss within 6 to 12 months', { exact: true }).first()).toBeVisible()
  await expect(page.getByText(/Weight, .*20\d\d/).first()).toBeVisible()
  await page.getByRole('link', { name: 'Open weight at home' }).first().click()
  await expect(page).toHaveURL(/trends\/weight$/)
  await checkPage(page)

  // Flagged, so it is in the report from the start, without the chart.
  await page.goto(`${base}/doctor`)
  await expect(page.getByRole('checkbox', { name: 'Weight and BMI at home' })).toBeChecked()
  await expect(page.getByText('Weight and BMI, measured at home')).toBeVisible()
  await expect(page.getByRole('checkbox', { name: 'With a chart of the weight readings' })).not.toBeChecked()

  // Without the points about the weight, it stands nowhere, also not beside the name.
  const sheet = page.getByRole('article', { name: 'Preview of the report' })
  await expect(sheet.locator('header')).toContainText('150 cm, 99.8 kg')
  await page.getByRole('checkbox', { name: 'BMI in the obesity range' }).uncheck()
  await page.getByRole('checkbox', { name: 'Weight loss' }).uncheck()
  await expect(sheet.locator('header')).toContainText('150 cm')
  await expect(sheet).not.toContainText('99.8')
})

test('home weight: a clarified BMI stays quiet until the weight goes up clearly', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  const base = await pagesOf(page, 'Alex Sample')
  const id = base.split('/')[2]!
  const headers = { 'x-blutbild-buddy': '1' }
  await page.request.patch(`/api/people/${id}`, { headers, data: { height_cm: 180 } })
  const add = async (value: string, ago: number) => {
    const answer = await page.request.post(`/api/people/${id}/weight`, { headers, data: { day: day(ago), value, unit: 'kg' } })
    expect(answer.ok()).toBe(true)
  }
  await add('100', 9)
  await page.goto(`${base}/risks/weight:obesity`)
  await page.getByRole('button', { name: 'Mark as clarified' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('It only comes back if your BMI reaches the next category')
  await dialog.getByLabel('What the doctor said').fill('Known, look at it again next year')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog).toBeHidden()
  await expect(page.getByText(/^Clarified on .* Noted by .* Weight at that time: 100 kg, BMI 30.9\.$/)).toBeVisible()
  await expect(page.getByText(/or your BMI reaches 35\.$/)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Clarified', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Mark as discussed' })).toBeHidden()
  await checkPage(page)

  // A new reading changes nothing, and the BMI is shown as before.
  await add('103', 5)
  await page.goto(`${base}/risks`)
  await expect(page.getByText('A doctor has explained everything the rules found.')).toBeVisible()
  await page.goto(`${base}/trends/weight`)
  await expect(page.getByText('31.8', { exact: true })).toBeVisible()
  await expect(page.getByText('obesity', { exact: true })).toBeVisible()
  await page.goto(`${base}/doctor`)
  const sheet = page.getByRole('article', { name: 'Preview of the report' })
  await expect(sheet).toContainText('Already clarified with a doctor')
  await expect(sheet).toContainText('BMI 31.8 kg/m²')
  await expect(sheet).toContainText('Known, look at it again next year')
  await checkPage(page)
  await page.getByRole('checkbox', { name: 'BMI in the obesity range' }).uncheck()
  await expect(sheet).not.toContainText('31.8')
  await expect(sheet).not.toContainText('Known, look at it again')

  await add('106', 1)
  await page.goto(`${base}/risks/weight:obesity`)
  await expect(page.getByText('You weigh over 5% more than at that time.')).toBeVisible()
  await expect(page.getByText(/^Clarified on .*, but open again\./)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Mark as clarified' })).toBeVisible()
  await checkPage(page)
})
