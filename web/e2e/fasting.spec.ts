import { checkPage, demo, signIn } from './server'
import { expect } from '@playwright/test'

const SHOTS = process.env.SHOTS

demo('glucose: the review asks whether it was fasting, and the data check asks about older values', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const api = `/api/people/${base.split('/')[2]}`
  const headers = { 'x-blutbild-buddy': '1' }
  // The pretend model finds glucose in a photo of this shape.
  const picture = await page.screenshot({ clip: { x: 0, y: 0, width: 300, height: 700 } })
  const sent = await page.request.post(`${api}/reports?name=sugar.png`, { headers, data: picture })
  expect(sent.ok()).toBe(true)
  const report = (await sent.json()).id
  await expect.poll(async () => (await (await page.request.get(`${api}/reports/${report}`)).json()).state).toBe('review')

  const phone = await open({ viewport: { width: 390, height: 844 }, locale: 'de-DE', colorScheme: 'light', deviceScaleFactor: 2 })
  await signIn(phone)
  await phone.goto(`${base}/reports/${report}`)
  await expect(phone.getByText('Im Bericht steht nicht, ob die Blutentnahme nüchtern war.')).toBeVisible()
  await expect(phone.getByRole('heading', { name: 'Glukose', exact: true })).toBeVisible()
  // No answer looks as if it was chosen already.
  await expect(phone.getByLabel('Marker').locator('option:checked')).toHaveText('Glukose (nüchtern?)')
  await checkPage(phone)
  if (SHOTS) {
    await phone.getByRole('heading', { name: 'Glukose', exact: true }).evaluate((one) => one.scrollIntoView())
    await phone.screenshot({ path: `${SHOTS}/question-phone-german.png` })
  }

  await page.goto(`${base}/reports/${report}`)
  await expect(page.getByRole('button', { name: /^Import/ })).toBeDisabled()
  await expect(page.getByRole('button', { name: 'Fasting', exact: true })).toBeVisible()
  await checkPage(page)
  await page.getByRole('button', { name: 'Not fasting', exact: true }).click()
  await page.getByRole('button', { name: /^Import/ }).click()
  await expect.poll(async () => (await (await page.request.get(`${api}/reports/${report}`)).json()).state).toBe('done')
  await page.goto(`${base}/trends/marker/glucose`)
  await expect(page.getByText('No range, because not fasting').first()).toBeVisible()

  // Saved by an older version, which did not ask.
  for (const [value, date] of [['104', '2025-03-02'], ['131', '2025-06-02']])
    expect((await page.request.post(`${api}/results`, { headers, data: {
      marker_id: 'glucose', name: 'Glukose', value, unit: 'mg/dl', range: '70 - 99', date, confirmed: true } })).ok()).toBe(true)
  await phone.goto(`${base}/results/check`)
  await expect(phone.getByRole('heading', { name: 'Glukose aus dem Labor: nüchtern oder nicht?' })).toHaveCount(2)
  await checkPage(phone)
  if (SHOTS) await phone.screenshot({ path: `${SHOTS}/check-phone-german.png` })
  await page.goto(`${base}/results/check`)
  const questions = page.getByRole('heading', { name: 'Glucose from the laboratory: fasting or not?' })
  await expect(questions).toHaveCount(2)
  await page.getByRole('button', { name: 'Fasting', exact: true }).first().click()
  await expect(questions).toHaveCount(1)
  await page.getByRole('button', { name: 'Not fasting', exact: true }).click()
  await expect(questions).toHaveCount(0)
  const results = (await (await page.request.get(`${api}/results`)).json()).results
  expect(results.filter((one: { marker_id: string }) => one.marker_id?.startsWith('glucose')).map(
    (one: { marker_id: string; status: string }) => [one.marker_id, one.status])).toEqual([
    ['glucose_fasting', 'above'], ['glucose', 'unknown'], ['glucose', 'unknown']])
})
