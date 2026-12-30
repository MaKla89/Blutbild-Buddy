import { devices, expect, type Page } from '@playwright/test'
import { checkPage, demo, signIn } from './server'

/** Saves another number for the newest potassium, as if it had been misread. */
async function misread(page: Page, base: string) {
  return page.evaluate(async (path) => {
    const all = (await fetch(`/api${path}/results`).then((one) => one.json())).results
    const one = all.filter((each: { marker_id: string }) => each.marker_id === 'potassium').at(-1)
    const { printed, date, time } = await fetch(`/api${path}/results/${one.id}`).then((each) => each.json())
    const answer = await fetch(`/api${path}/results/${one.id}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json', 'X-Blutbild-Buddy': '1' },
      body: JSON.stringify({ marker_id: 'potassium', date, time, value: '4,8', unit: printed.unit, range: printed.range, confirmed: true }),
    })
    return { ok: answer.ok, id: one.id, report: one.report_id, date }
  }, base.replace('/p/', '/people/'))
}

demo('saved values are checked against their reports', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  expect((await misread(page, base)).ok).toBe(true)
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: 'Check values against the reports' }).click()
  const box = page.getByRole('region', { name: 'Check values against the reports' })
  await expect(box).toContainText('5 reports have not been checked yet.')
  await expect(box).toContainText('1 report is not included, because its review is not finished.')
  await box.getByRole('button', { name: 'Check all reports' }).click()
  await expect(box).toContainText('All reports are checked, with', { timeout: 30_000 })
  await expect(box).toContainText('1 difference from the reports')
  await checkPage(page)
  await box.getByRole('link', { name: 'Look at them' }).click()
  const card = page.getByRole('listitem', { name: 'Potassium' })
  await expect(card).toContainText('4,8 mmol/l')
  await expect(card).toContainText('4,4 mmol/l')
  await expect(card.getByRole('region', { name: 'Part of the report: Potassium' })).toBeVisible()
  await checkPage(page)
  await card.getByRole('button', { name: /^Take the new reading/ }).click()
  await expect(card).toContainText('New reading saved')
  await expect(page.getByRole('status').filter({ hasText: 'Everything is answered' })).toBeVisible()
  await page.getByRole('link', { name: 'Back to the data check' }).first().click()
  await expect(box).not.toContainText('1 difference')
  await box.getByRole('button', { name: 'Check all again' }).click()
  await expect(box).toContainText('All reports are checked, with', { timeout: 30_000 })
  await expect(box).not.toContainText('1 difference')
})

demo('every kind of difference on a phone', async ({ open }) => {
  const { defaultBrowserType: _, ...phone } = devices['iPhone SE']
  const page = await open(phone)
  const base = await signIn(page)
  const { id, report, date } = await misread(page, base)
  const rest = { report_id: report, page: 1, column: 'Ergebnis' }
  const texts = (value: string) => ({ value, unit: 'mmol/l', range: '3,5 - 5,1' })
  const items = [
    { ...rest, key: 'a', kind: 'differs', name: 'Kalium', marker: 'potassium', results: [id], sure: false, saved: texts('4,8'), read: texts('4,3'), other: texts('4,6') },
    { ...rest, key: 'b', kind: 'missed', name: 'Calcium', marker: 'calcium', results: [], sure: false, read: texts('2,41'), other: null, undated: true,
      content: { marker_id: 'calcium', name: 'Calcium', value: '2,41', unit: 'mmol/l', range: '2,20 - 2,65', note: '', date: null, time: null } },
    { ...rest, key: 'c', kind: 'not_found', name: 'Kalium', marker: 'potassium', results: [id], sure: false, saved: texts('4,8'), read: null, other: null },
    { ...rest, key: 'd', kind: 'day', name: 'Kalium', marker: 'potassium', results: [id, 'x'], sure: true, was: '2024-05-02', day: '2021-05-02' },
  ]
  const answers: Record<string, unknown>[] = []
  await page.route('**/recheck', async (route) => route.fulfill({ json: { ...await (await route.fetch()).json(), items } }))
  await page.route('**/recheck/answer', async (route) => {
    answers.push(route.request().postDataJSON())
    await route.fulfill({ json: { ok: true } })
  })
  await page.route('**/places', (route) => route.fulfill({ json: {} }))  // as for a scan
  await page.goto(`${base}/overview`)
  await page.getByRole('region', { name: 'Next steps' }).getByRole('link', { name: '4 differences from the reports' }).click()
  await expect(page.getByText('The app cannot mark the place on this page.')).toBeVisible()
  await expect(page.getByText('Second look', { exact: true })).toBeVisible()
  await checkPage(page)
  // Its day is not known, so it is asked for.
  const missed = page.getByRole('listitem', { name: 'Calcium' })
  await missed.getByRole('button', { name: /^Add value/ }).click()
  await missed.locator('input[type=date]').fill(date)
  await checkPage(page)
  await missed.getByRole('button', { name: 'Save' }).click()
  await expect(missed).toContainText('Added')
  await page.getByRole('listitem', { name: 'Another day for 2 values' }).getByRole('button', { name: /^Saved day is right/ }).click()
  await expect(page.getByText('2 of 4 left')).toBeVisible()
  expect(answers.map((one) => [one.key, one.action])).toEqual([['b', 'accept'], ['d', 'keep']])
  expect(answers[0]!.value).toMatchObject({ marker_id: 'calcium', value: '2,41', date })
})
