import { devices, expect, type Page } from '@playwright/test'
import { addPerson, checkPage, pagesOf, setUp, test } from './server'

const headers = { 'x-blutbild-buddy': '1' }

async function start(page: Page, code: string) {
  await setUp(page, code)
  await addPerson(page, 'Alex Sample')
  const base = await pagesOf(page, 'Alex Sample')
  return { base, api: `/api/people/${base.split('/')[2]}` }
}

test('medication: begin, change, stop, correct and delete', async ({ server, open }) => {
  const page = await open()
  const { base, api } = await start(page, server.code)
  await page.request.patch(api, { headers, data: { context: 'Takes something for the heart' } })
  await page.goto(`${base}/results/medication`)
  await expect(page.getByText('Takes something for the heart')).toBeVisible()

  await page.getByRole('link', { name: 'Add medication' }).click()
  await page.getByLabel('Name of the medication').fill('Invented-pril')
  await page.getByLabel('Date known').selectOption('month')
  await page.getByLabel('Month', { exact: true }).selectOption('03')
  await page.getByLabel('Year', { exact: true }).fill('2024')
  await page.getByLabel('Dose each time').fill('2,5')
  await page.getByLabel('Why do you take it?').fill('high blood pressure')
  await checkPage(page)
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Invented-pril' })).toBeVisible()
  await expect(page.getByText('2.5 mg, once a day, since Mar 2024')).toBeVisible()

  await page.getByRole('button', { name: 'Change the dose or stop' }).click()
  await page.getByLabel('Since', { exact: true }).fill('2025-02-03')
  await page.getByLabel('Dose each time').fill('5')
  await page.getByLabel('Why was the dose changed?').fill('still too high')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('5 mg, once a day, since 3 February 2025')).toBeVisible()

  // An end before the first dose makes no sense, and nothing that was typed in is lost.
  await page.getByRole('button', { name: 'Change the dose or stop' }).click()
  await page.getByLabel('I don’t take this medication any longer').check()
  await expect(page.getByLabel('Dose each time')).toHaveCount(0)
  await page.getByLabel('Why was it stopped?').fill('cough')
  await page.getByLabel('Stopped on').fill('2023-01-01')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('An end must come after a dose.')).toBeVisible()
  await page.getByLabel('Stopped on').fill('2025-09-01')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Reason: cough')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Not taken any more' })).toBeVisible()
  await checkPage(page)

  await page.getByRole('link', { name: 'See the trend' }).click()
  await expect(page.getByRole('img', { name: /Chart of the doses of Invented-pril: 3 entries since Mar 2024/ })).toBeVisible()
  await page.getByText('All 3 entries with their reasons').click()
  await expect(page.getByRole('cell', { name: 'still too high' })).toBeVisible()
  await checkPage(page)
  await page.getByRole('link', { name: 'Invented-pril' }).click()

  // Corrected, then the end is taken back.
  await page.getByRole('button', { name: /^Change: 2.5 mg/ }).click()
  await expect(page.getByLabel('Year', { exact: true })).toHaveValue('2024')
  await page.getByLabel('Dose each time').fill('1.25')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('1.25 mg, once a day')).toBeVisible()
  await page.getByRole('button', { name: /^Remove: Not taken any more/ }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Remove' }).click()
  await expect(page.getByText('5 mg, once a day, since 3 February 2025')).toBeVisible()

  await page.getByRole('button', { name: 'Delete medication' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete medication' }).click()
  await expect(page.getByRole('heading', { name: 'Invented-pril' })).toBeHidden()
  await expect(page.getByText('Takes something for the heart')).toBeVisible()
})

test('medication stands below other trends and in the report for the doctor', async ({ server, open }) => {
  const page = await open({ ...devices['Pixel 7'], locale: 'en-GB' })
  const { base, api } = await start(page, server.code)
  const add = async (name: string, ...steps: object[]) => {
    const [first, ...more] = steps
    const answer = await page.request.post(`${api}/medications`, { headers, data: { name, first } })
    const { id } = await answer.json()
    for (const data of more) expect((await page.request.post(`${api}/medications/${id}/steps`, { headers, data })).ok()).toBe(true)
  }
  await add('Taken-now', { day: '2023-01-01', precision: 'year', amount: 1, unit: 'tablet', frequency: 'daily' },
    { day: '2025-03-01', amount: 20, unit: 'mg', frequency: 'daily', reason: 'another brand' })
  await add('Long-ago', { day: '2020-01-01', amount: 400, unit: 'mg', frequency: 'needed' }, { day: '2021-01-01', amount: 0 })
  for (const day of ['2025-01-02', '2025-06-02'])
    await page.request.post(`${api}/weight`, { headers, data: { day, value: '80', unit: 'kg' } })

  await page.goto(`${base}/trends/weight`)
  await expect(page.getByText('1 change of medication in this time')).toBeVisible()
  await expect(page.getByText('1 tablet, once a day → 20 mg, once a day')).toBeVisible()
  const marks = page.locator('svg[data-changes]')
  await expect(marks).toContainText('1')
  await checkPage(page)
  // Who does not want the marks hides them in all charts, also the next time.
  await page.getByLabel('Mark changes of medication in the chart').uncheck()
  await expect(marks).toHaveCount(0)
  await page.reload()
  await expect(page.getByText('1 tablet, once a day → 20 mg, once a day')).toBeVisible()
  await expect(marks).toHaveCount(0)
  await page.getByLabel('Mark changes of medication in the chart').check()
  await expect(marks).toBeVisible()

  // Changes on neighbouring days share a mark. One after the newest reading has no place in the chart.
  await add('Short-time', { day: '2025-03-02', amount: 1, unit: 'tablet' }, { day: '2025-03-03', amount: 0 })
  await add('Later', { day: '2025-11-01', precision: 'month', amount: 1, unit: 'tablet' })
  await page.reload()
  await expect(marks).toContainText('1–3')
  await expect(page.getByText('After the last point in the chart')).toHaveCount(1)
  await checkPage(page)

  await page.goto(`${base}/trends/medication`)
  await expect(page.getByText('These doses cannot be compared')).toBeVisible()
  await expect(page.getByText('1 medication ended before this time.')).toBeVisible()
  await checkPage(page)
  await page.getByRole('button', { name: 'All', exact: true }).click()
  await expect(page.getByRole('link', { name: 'Long-ago' })).toBeVisible()

  // On a phone, the list comes first.
  await page.goto(`${base}/results/medication`)
  await expect(page.getByRole('button', { name: 'Change the dose or stop' })).toBeHidden()
  await page.getByRole('link', { name: /Taken-now/ }).click()
  await checkPage(page)

  await page.goto(`${base}/doctor`)
  const report = page.getByRole('article')
  await expect(report).toContainText('20 mg, once a day, since 1 March 2025; another brand')
  await expect(report).toContainText('left out here: earlier medication and weight with BMI at home')
  await expect(report).not.toContainText('Long-ago')
  await page.getByRole('checkbox', { name: 'Also what is not taken any more' }).check()
  await expect(report).toContainText('Long-ago')
  await checkPage(page)
})
