import { execFileSync } from 'node:child_process'
import { devices, expect, type Page, type Route } from '@playwright/test'
import { addPerson, checkPage, demo, pagesOf, PASSWORD, setUp, signIn, test } from './server'

const SHOTS = process.env.SHOTS

/** The month of a demo report, as the page writes it. The demo data counts its days back from today. */
function monthOf(ago: number) {
  const now = new Date()
  return new Intl.DateTimeFormat('en-GB', { month: 'short', year: 'numeric' })
    .format(new Date(now.getFullYear(), now.getMonth(), now.getDate() - ago))
}

/** Leaving the page before the file has arrived would stop the upload. */
async function uploadReport(page: Page, file: { name: string; mimeType: string; buffer: Buffer }) {
  const sent = page.waitForResponse((one) => one.request().method() === 'POST' && /\/reports(\?|$)/.test(one.url()))
  await page.getByTestId('upload').setInputFiles(file)
  expect((await sent).ok()).toBe(true)
}

demo('from the review to the overview', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    '2 areas are notable, 3 worth watching')

  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: 'Review now' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('2 questions are left')
  await expect(page.getByRole('button', { name: /^Import/ })).toBeDisabled()
  await expect(page.getByRole('img', { name: /^Page 1 of the report/ })).toBeVisible()
  await expect(page.getByText('The decimal point may be missing.')).toBeVisible()
  // The form shows what the first button saves, and the other one names its value too.
  await expect(page.getByText('4,4 mmol/l instead of 44 mmol/l')).toBeVisible()
  const field = page.getByLabel('Value', { exact: true })
  await expect(field).toHaveValue('4,4')
  await expect(page.getByRole('button', { name: 'Correct as read: 44 mmol/l' })).toBeVisible()
  await field.fill('4,5')
  await expect(page.getByRole('button', { name: 'Use the suggestion' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Save and import' })).toBeVisible()
  await field.fill('4,4')
  await page.getByRole('button', { name: 'Use the suggestion: 4,4 mmol/l' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('1 question is left')
  await page.getByRole('button', { name: 'Don’t import' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')

  // An answer can be taken back, and something missing can be added.
  // An answered question has no form, so that nobody takes it for an open one.
  await expect(page.getByText('Question 2 of 2, answered')).toBeVisible()
  await expect(page.getByText('Answered: will not be imported')).toBeVisible()
  await page.getByRole('button', { name: /^Potassium/ }).click()
  await expect(page.getByText('Question 1 of 2, answered')).toBeVisible()
  await expect(page.getByText('Answered: will be imported')).toBeVisible()
  await expect(page.getByLabel('Value', { exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Next open question' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Change answer' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('1 question is left')
  await expect(page.getByText('Question 1 of 2', { exact: true })).toBeVisible()
  // From an answered question to the open one. The numbers stay after loading the page again.
  await page.reload()
  await page.getByRole('button', { name: 'Next', exact: true }).click()
  await expect(page.getByText('Question 2 of 2, answered')).toBeVisible()
  await page.getByRole('button', { name: 'Next open question' }).click()
  await page.getByRole('button', { name: 'Use the suggestion' }).click()
  await page.getByRole('button', { name: 'Add a missing value' }).click()
  await page.getByLabel('Marker', { exact: true }).selectOption({ label: 'Sodium' })
  await page.getByLabel('Value', { exact: true }).fill('abc xyz')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(page.getByRole('alert').filter({ hasText: 'cannot be understood' })).toBeVisible()
  await page.getByLabel('Value', { exact: true }).fill('141')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(page.getByText('Saved. You can add the next one.')).toBeVisible()
  await page.getByRole('button', { name: 'Import 7 entries' }).click()
  await expect(page.getByText('7 entries saved.')).toBeVisible()

  await page.goto(`${base}/results`)
  await expect(page.getByRole('button', { name: /^Potassium, .*: 4.4 mmol\/l, In range/ })).toHaveCount(5)
  await expect(page.getByRole('button', { name: /^Sodium, .*: 141 mmol\/l/ })).toHaveCount(1)
})

demo('a report in another language, and many texts at once', async ({ open }) => {
  const page = await open()
  await signIn(page)
  const base = await pagesOf(page, 'Robin Sample')
  await page.goto(`${base}/reports`)
  await expect(page.getByText('Nothing is imported before you have reviewed it.')).toBeVisible()
  await page.getByRole('button', { name: 'Review later' }).click()
  await expect(page.getByRole('link', { name: 'Review now' })).toBeHidden()
  await page.getByRole('link', { name: /^Review/ }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('8 questions are left')
  const names = page.locator('section').filter({ hasText: '8 names or results that are not certain' })
  await expect(names.getByRole('listitem').filter({ hasText: 'Plaquettes' })).toContainText('Platelets')
  await checkPage(page)
  await names.getByRole('button', { name: 'Change: Kaliémie' }).click()
  await expect(page.getByText('The report says “Kaliémie”. The language model takes this for “Potassium”.')).toBeVisible()
  await names.getByRole('button', { name: 'All 8 are right' }).click()
  await page.getByRole('button', { name: 'Import 8 entries' }).click()
  await expect(page.getByText('8 entries saved.')).toBeVisible()

  await page.goto(`${base}/risks`)
  await page.getByText('Show which texts').click()
  const link = page.locator('details').getByRole('link').first()
  await expect(link).toContainText('not written yet')
  await link.click()
  await expect(page).toHaveURL(/\/risks\/.+/)
  await page.getByRole('button', { name: /^Write all risk texts \(\d+\)/ }).click()
  await expect(page.getByRole('button', { name: /^Update: / })).toBeVisible()
  await expect(page.getByRole('button', { name: /^Write all risk texts/ })).toBeHidden()
  await page.goto(`${base}/overview`)
  await page.getByRole('button', { name: /^Write \d+ missing or outdated texts$/ }).click()
  await expect(page.getByRole('button', { name: 'Update: Summary' })).toBeVisible()
  await expect(page.getByRole('button', { name: /^Write the summary/ })).toBeHidden()
})

demo('a list says which texts are missing or outdated', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const list = page.locator('details').filter({ hasText: 'Show which texts' })
  const update = page.getByRole('button', { name: /^Write \d+ missing or outdated texts?$/ })
  // All texts of this person are written.
  await expect(page.getByRole('button', { name: 'Update: Summary' })).toBeVisible()
  await expect(list).toHaveCount(0)

  // A high liver value: only the texts that know it are outdated.
  expect(await page.evaluate((url) => fetch(`${url}/results`, {
    method: 'POST', headers: { 'content-type': 'application/json', 'x-blutbild-buddy': '1' },
    body: JSON.stringify({ marker_id: 'ggt', date: new Date().toLocaleDateString('sv'), value: '200', unit: 'U/l' }),
  }).then((one) => one.status), base.replace('/p/', '/api/people/'))).toBe(200)
  await page.reload()
  await list.getByText('Show which texts').click()
  const count = Number((await update.textContent())!.match(/\d+/)![0])
  await expect(list.getByRole('listitem')).toHaveCount(count)
  await expect(list.getByRole('listitem').filter({ hasText: 'Summary' })).toContainText('outdated')
  await expect(list.getByRole('listitem').filter({ hasText: 'Liver' })).toHaveText(/Area, outdated$/)
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/list.png` })
  await list.getByRole('link', { name: /^Liver/ }).click()
  await expect(page).toHaveURL(/area=liver$/)

  // One that is left does not disappear.
  await page.getByRole('button', { name: 'Update: Summary' }).click()
  await expect(list.getByRole('listitem').filter({ hasText: 'Summary' })).toHaveCount(0)
  await expect(list.getByRole('listitem').filter({ hasText: 'Liver' })).toHaveCount(1)

  await page.goto(`${base}/trends`)
  const own = page.locator('section').filter({ has: page.getByRole('heading', { name: /^Interpretations for/ }) }).locator('details')
  await own.getByText('Show which texts').click()
  await expect(own.getByRole('link', { name: /GT/ }).first()).toContainText('outdated')
  await checkPage(page)
})

demo('the overview says what is included', async ({ open }) => {
  const page = await open()
  const robin = (await signIn(page), await pagesOf(page, 'Robin Sample'))
  await page.goto(`${robin}/reports`)
  await page.getByRole('link', { name: 'Review now' }).click()
  await page.getByRole('button', { name: 'All 8 are right' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')

  const base = await page.evaluate(() => location.pathname)
  // To the overview at once, while a slow server is still saving.
  await page.route('**/import', async (route) => {
    await new Promise((done) => setTimeout(done, 1500))
    await route.continue()
  })
  await page.goto(base)
  await page.getByRole('button', { name: 'Import 8 entries' }).click()
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  await page.getByText('What is included here?').click()
  await expect(page.getByText(/^All 8 saved values are included\. Last import: .*, 8 entries\.$/)).toBeVisible()

  // Somebody else changes something: shown when the overview is opened again later.
  await page.clock.install()
  await page.goto(`${robin}/overview`)
  const path = robin.replace('/p/', '/api/people/')
  const add = (day: string) => page.evaluate(([url, date]) => fetch(`${url}/results`, {
    method: 'POST', headers: { 'content-type': 'application/json', 'x-blutbild-buddy': '1' },
    body: JSON.stringify({ marker_id: 'crp', date, value: '1', unit: 'mg/l' }),
  }).then((one) => one.status), [path, day])
  expect(await add('2026-01-02')).toBe(200)
  await page.clock.fastForward(31_000)
  await page.getByRole('link', { name: 'Risks', exact: true }).click()
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  await page.getByText('What is included here?').click()
  await expect(page.getByText(/^All 9 saved values are included/)).toBeVisible()

  // Nothing pretends to be new if the server cannot be reached.
  await page.route('**/results', (route) => route.fulfill({ status: 503, json: { error: 'failed' } }))
  await page.clock.fastForward(31_000)
  await page.getByRole('link', { name: 'Risks', exact: true }).click()
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  await expect(page.getByText('you may see older values')).toBeVisible()
  // Not while it is still trying, or it recovers without the button.
  await expect(page.getByRole('button', { name: 'Try again' })).toBeEnabled()
  await page.unroute('**/results')
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByText('you may see older values')).toBeHidden()
})

demo('close the details of a value', async ({ open }) => {
  const page = await open({ viewport: { width: 1280, height: 900 } })
  const base = await signIn(page)
  await page.goto(`${base}/results`)
  const value = page.getByRole('button', { name: /^TSH,/ }).last()
  const details = page.getByRole('region', { name: 'Selected value' })
  const table = page.getByRole('region', { name: 'Lab values by date' })
  const width = async () => (await table.boundingBox())!.width
  const full = await width()
  await value.click()
  await expect(details.getByRole('heading', { name: 'TSH' })).toBeVisible()
  expect(await width()).toBeLessThan(full)
  await details.getByRole('button', { name: 'Close' }).click()
  await expect(details).toBeHidden()
  expect(await width()).toBe(full)
  await expect(value).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(details).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(details).toBeHidden()
  await value.click()
  await value.click()
  await expect(details).toBeHidden()
})

demo('confirmed but not imported', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await expect(page.getByRole('link', { name: '1 report to review' })).toBeVisible()
  // What is missing is named, and what is there counts.
  await page.goto(`${base}/overview?area=urine`)
  await expect(page.getByText(/^Nothing stands out in the current values\. For a full picture, current values are missing for: /)).toBeVisible()
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: 'Review now' }).click()
  // On a slow connection, the next question takes a moment. Until then, a quick second click
  // must not change the answer that was just given.
  await page.route(/\/reports\/[^/]+$/, async (route) => {
    await new Promise((done) => setTimeout(done, 700))
    await route.continue()
  })
  await page.getByRole('button', { name: 'Use the suggestion' }).click()
  await page.getByRole('button', { name: 'Don’t import' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')
  await page.unroute(/\/reports\/[^/]+$/)
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  await page.getByRole('link', { name: '1 reviewed report is not imported yet' }).click()
  await expect(page.getByRole('button', { name: /^Import \d+ entries/ })).toBeEnabled()
})

demo('correct a value, undo it, and answer the data check', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/results`)
  await page.getByLabel('Search markers').fill('tsh')
  await page.getByRole('button', { name: /^TSH,/ }).last().click()
  await page.getByLabel('Value', { exact: true }).fill('182')
  await page.getByRole('button', { name: 'Save correction' }).click()
  // The app asks back once, and another number takes the question away.
  await expect(page.getByRole('alert').filter({ hasText: 'The decimal point may be missing.' })).toBeVisible()
  await page.getByLabel('Value', { exact: true }).fill('18')
  await expect(page.getByText('Please check this value once more')).toHaveCount(0)
  await page.getByLabel('Value', { exact: true }).fill('182')
  await page.getByRole('button', { name: 'Save correction' }).click()
  await page.getByRole('button', { name: 'It is right, save it' }).click()
  await expect(page.getByRole('button', { name: /^TSH, .*: 182 mU\/l, Clearly above range.*corrected/ })).toBeVisible()

  await page.getByRole('link', { name: /^Data check/ }).click()
  await expect(page.getByText('1 question about the saved values.')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'TSH is far away from the other values' })).toBeVisible()
  await page.getByRole('button', { name: 'Use suggestion' }).click()
  await expect(page.getByText('Nothing stands out in the saved values.')).toBeVisible()
  await page.getByRole('button', { name: /^Undo:/ }).first().click()
  await expect(page.getByText('1 question about the saved values.')).toBeVisible()
  await page.getByRole('button', { name: 'It is right like this' }).click()
  await expect(page.getByText('Nothing stands out in the saved values.')).toBeVisible()
  await page.getByRole('button', { name: /^Show 1 answered/ }).click()
  await page.getByRole('button', { name: 'Ask again' }).click()
  await expect(page.getByText('1 question about the saved values.')).toBeVisible()

  await page.goto(`${base}/risks`)
  await expect(page.getByRole('link', { name: /^TSH above the range/ })).toBeVisible()
})

demo('leave out values that are saved twice, all at once', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/results?add=1`)
  for (const [name, value, unit, again] of [['Ferritin', '81', 'µg/l'], ['Ferritin', '81', 'µg/l', 'again'], ['Natrium', '139', 'mmol/l'], ['Natrium', '139', 'mmol/l', 'again']]) {
    await page.getByLabel('Date of the sample').fill('2026-01-05')
    await page.getByLabel('Name of the marker').fill(name!)
    await expect(page.getByText(/^The app knows this as/)).toBeVisible()
    await page.getByLabel('Value', { exact: true }).fill(value!)
    await page.getByLabel('Unit', { exact: true }).fill(unit!)
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    if (again) {
      await expect(page.getByText('The same value is already saved for this day.')).toBeVisible()
      await checkPage(page)
      await page.getByRole('button', { name: 'It is right, save it' }).click()
    }
    await expect(page.getByText('Saved. You can add the next one.')).toBeVisible()
  }
  await page.goto(`${base}/results`)
  const copies = page.getByRole('button', { name: /^Ferritin, 5 Jan.* 81 / })
  await expect(copies).toHaveCount(2)
  await page.getByRole('link', { name: /^Data check/ }).click()
  await expect(page.getByRole('heading', { name: 'Ferritin is saved twice for the same day' })).toBeVisible()
  await checkPage(page)
  await page.getByRole('button', { name: 'Filter out all 2 duplicates' }).click()
  await expect(page.getByRole('heading', { name: /is saved twice/ })).toHaveCount(0)
  await page.getByRole('link', { name: 'Lab values' }).click()
  await expect(copies).toHaveCount(1)
  await page.getByRole('button', { name: /^Corrected or left out/ }).click()
  await expect(copies).toHaveCount(2)
  await page.getByRole('link', { name: /^Data check/ }).click()
  await page.getByRole('button', { name: 'Undo: left out, 2 values' }).click()
  await expect(page.getByRole('button', { name: 'Filter out all 2 duplicates' })).toBeVisible()
})

demo('names the app does not know: compare, put together, add as a marker', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/results?add=1`)
  const add = async (day: string, name: string, value: string, range: string) => {
    await page.getByLabel('Date of the sample').fill(day)
    await page.getByLabel('Name of the marker').fill(name)
    await page.getByLabel('Value', { exact: true }).fill(value)
    await page.getByLabel('Unit', { exact: true }).fill('ng/ml')
    await page.getByLabel('Range as printed').fill(range)
  }
  const save = async () => {
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(page.getByText('Saved. You can add the next one.')).toBeVisible()
  }
  // A known name is offered as the known marker.
  await add('2026-01-05', 'Ferritin', '80', '')
  await expect(page.getByText('The app knows this as Ferritin.')).toBeVisible()
  await add('2026-01-05', 'Osteocalcin', '21', '14 - 42')
  await save()
  await add('2026-02-05', 'Osteocalcin', '24', '')
  await save()
  await add('2026-03-05', 'Bone-Gla-Protein', '26', '140 - 420')
  await page.getByRole('button', { name: 'Check name and range with the language model' }).click()
  await expect(page.getByText('You already have values under the name “Osteocalcin”.')).toBeVisible()
  await expect(page.getByText(/^The entered range is far from that/)).toBeVisible()
  await checkPage(page)
  await save()

  await page.getByRole('link', { name: /^Data check/ }).click()
  await expect(page.getByRole('heading', { name: '2 markers the app does not know' })).toBeVisible()
  await page.getByRole('button', { name: 'Compare names and ranges' }).click()
  await expect(page.getByRole('heading', { name: 'Is “Bone-Gla-Protein” the same as “Osteocalcin”?' })).toBeVisible()
  await page.getByText('Show these markers').click()
  await expect(page.getByText(/^The printed range is far from that/)).toBeVisible()
  await checkPage(page)
  await page.getByRole('button', { name: 'Yes, put together' }).click()
  await expect(page.getByRole('heading', { name: '1 marker the app does not know' })).toBeVisible()
  await expect(page.getByText('Also printed as Bone-Gla-Protein')).toBeVisible()

  await page.getByRole('button', { name: 'Add as own marker: Osteocalcin' }).click()
  await expect(page.getByLabel('Range from')).toHaveValue('140')
  await expect(page.getByText('This range is printed in your report.')).toBeVisible()
  await page.getByLabel('Range from').fill('14')
  await page.getByLabel('Range to').fill('42')
  await expect(page.getByLabel('Area')).toHaveValue('vitamins')
  await checkPage(page)
  await page.getByRole('button', { name: 'Add the marker' }).click()
  await expect(page.getByRole('heading', { name: /the app does not know$/ })).toHaveCount(0)
  // All three values moved at once, and could be moved back at once.
  await expect(page.getByRole('button', { name: /^Undo: Osteocalcin.*3 values$/ })).toBeVisible()
  await page.goto(`${base}/trends/marker/own_osteocalcin`)
  await expect(page.getByText('All 3 values as a table')).toBeVisible()
})

demo('every unit that cannot be converted has its own chart', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const add = async (marker_id: string, value: string, unit: string, range: string, date: string) =>
    expect((await page.request.post(`/api/people/${base.split('/')[2]}/results`, {
      headers: { 'x-blutbild-buddy': '1' }, data: { marker_id, value, unit, range, date, confirmed: true },
    })).ok()).toBe(true)
  // The laboratory changed the unit.
  await add('lipoprotein_a', '38', 'mg/dl', '<30', '2024-02-01')
  await add('lipoprotein_a', '41', 'mg/dl', '<30', '2025-02-01')
  await add('lipoprotein_a', '92', 'nmol/l', '<75', '2026-02-01')
  // One result, printed in two units.
  await add('hba1c', '5.9', '%', '4-5.6', '2026-12-20')
  await add('hba1c', '41', 'mmol/mol', '20-38', '2026-12-20')

  await page.goto(`${base}/trends/marker/lipoprotein_a`)
  const charts = page.getByRole('img', { name: /^Chart of Lipoprotein \(a\)/ })
  await expect(charts).toHaveCount(2)
  await expect(charts.first()).toHaveAccessibleName(/: 1 values .* Newest value 92 nmol\/l/)
  await expect(charts.last()).toHaveAccessibleName(/: 2 values .* Newest value 41 mg\/dl/)
  await expect(charts.last()).toContainText('Upper limit 30')
  await expect(page.getByText('These units cannot be converted into each other')).toBeVisible()
  await checkPage(page)

  await page.goto(`${base}/trends/marker/hba1c`)
  const one = page.getByRole('img', { name: /^Chart of HbA1c/ })
  await expect(one).toHaveCount(1)
  await expect(one).toHaveAccessibleName(/: 5 values .* Newest value 5.9 %/)
  await expect(page.getByText('All 6 values as a table')).toBeVisible()
  await expect(page.getByText('These units cannot be converted into each other')).toBeHidden()
})

demo('a report for the doctor', async ({ open }) => {
  const page = await open()
  await signIn(page)
  await page.getByRole('link', { name: 'Report for your doctor' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Report for your doctor')
  const sheet = page.getByRole('article', { name: 'Preview of the report' })
  await expect(sheet).toContainText('Alex Sample')
  await expect(sheet).toContainText('LDL cholesterol 151 mg/dl')
  await expect(sheet).toContainText('Last 30 days: 137/85 mmHg')
  await expect(sheet).toContainText('Vitamin D (25-OH) below the range')
  await expect(sheet).toContainText(`Before: 138 (${monthOf(730)}), 129 (${monthOf(1105)}), 121 (${monthOf(1480)})`)
  // Short at first, and the last lines name the parts that are missing.
  const within = page.getByRole('checkbox', { name: 'Values within the range' })
  for (const one of ['Known conditions and notes', 'Blood pressure and pulse at home'])
    await expect(page.getByRole('checkbox', { name: one })).toBeChecked()
  for (const one of ['Other findings in words', 'With a chart of the averages', 'Table of all newest values'])
    await expect(page.getByRole('checkbox', { name: one })).not.toBeChecked()
  await expect(within).not.toBeChecked()
  await expect(sheet.getByRole('heading', { name: 'Within the range' })).toBeHidden()
  await expect(sheet).toContainText(/Saved, but left out here: .*values within the range/)
  await within.check()
  await expect(sheet.getByRole('heading', { name: 'Within the range' })).toBeVisible()
  await expect(sheet).not.toContainText(/left out here: .*values within the range/)
  await within.uncheck()
  // What is left out is nowhere in the report.
  await page.getByLabel('Vitamin D (25-OH) below the range').uncheck()
  await page.getByLabel('Table of all newest values').check()
  await expect(sheet.getByRole('table')).toBeVisible()
  await expect(sheet).not.toContainText(/vitamin D(?!3)/i)
  await page.getByLabel('Your questions for the appointment').fill('Which target suits me?')
  await expect(sheet).toContainText('Which target suits me?')
  await page.getByLabel('Language of the report').selectOption('de')
  await expect(sheet).toContainText('Zu besprechen')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Report for your doctor')
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  // Only the report is printed.
  await page.emulateMedia({ media: 'print' })
  await expect(sheet).toBeVisible()
  await expect(page.getByRole('button', { name: 'Print or save as PDF' })).toBeHidden()
  await expect(page.getByRole('banner')).toBeHidden()
})

demo('the report for the doctor: old values, charts and ideas are options', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/doctor`)
  const sheet = page.getByRole('article', { name: 'Preview of the report' })
  // Old values are left out, and the report says so without naming them.
  const old = page.getByLabel('Values that are too old')
  await expect(old).not.toBeChecked()
  await expect(sheet).not.toContainText('CRP')
  await expect(sheet).toContainText('Some values that were not measured for a long time are left out.')
  await page.getByLabel('Table of all newest values').check()
  await expect(sheet).not.toContainText('CRP')
  await old.check()
  await expect(sheet.getByRole('heading', { name: 'Not measured for a long time' })).toBeVisible()
  await expect(sheet).toContainText('CRP 1.4 mg/l')
  await expect(sheet).not.toContainText('are left out')
  await page.getByLabel('Inflammation and immunity: values are too old').uncheck()
  await expect(sheet).not.toContainText('CRP')

  const chart = sheet.getByRole('img', { name: /blood pressure/i })
  await expect(chart).toBeHidden()
  await expect(sheet).toContainText('Last 30 days: 137/85 mmHg')
  await page.getByLabel('With a chart of the averages').check()
  await expect(chart).toBeVisible()
  await page.getByLabel('Blood pressure and pulse at home').uncheck()
  await expect(page.getByLabel('With a chart of the averages')).toBeHidden()
  await expect(chart).toBeHidden()

  await expect(page.getByText('There is no analysis yet.')).toBeVisible()
  await page.goto(`${base}/risks/holistic`)
  await page.getByRole('button', { name: 'Start the analysis' }).click()
  await expect(page.getByText('The big picture')).toBeVisible({ timeout: 30_000 })
  await page.goto(`${base}/doctor`)
  const vitamin = page.getByLabel('Pronounced vitamin D deficiency')
  await expect(vitamin).not.toBeChecked()
  await expect(sheet).not.toContainText('Ideas of a language model')
  await page.getByLabel('Beginning metabolic syndrome').check()
  await vitamin.check()
  await expect(sheet).toContainText('Ideas of a language model, to discuss')
  await expect(sheet).toContainText('They are no diagnoses')
  await expect(sheet).toContainText(`Based on: Vitamin D (25-OH) 9 µg/l (${monthOf(23)})`)
  await expect(sheet).not.toContainText(/\[\d/)
  await checkPage(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await checkPage(page)
  // An idea about something that was left out goes as well.
  await page.getByLabel('Vitamin D (25-OH) below the range').uncheck()
  await expect(page.getByText('Builds on something that you left out.')).toBeVisible()
  // Vitamin D3 is a medication in the demo, and stays.
  await expect(sheet).not.toContainText(/vitamin D(?!3)/i)
  await expect(sheet).toContainText('Beginning metabolic syndrome')
  // The analysis exists in one language only.
  await page.getByLabel('Language of the report').selectOption('de')
  await expect(page.getByText('The analysis only exists in English.')).toBeVisible()
  await expect(sheet).toContainText('Ideen eines Sprachmodells, zum Besprechen')
})

demo('findings, risks and a personal target', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/risks`)
  await page.getByRole('link', { name: /^High blood pressure and high LDL cholesterol/ }).click()
  await page.getByRole('button', { name: 'Mark as discussed' }).click()
  await page.getByLabel('Note').fill('New target agreed')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('New target agreed')).toBeVisible()
  await expect(page.getByText(/Noted by Admin/)).toBeVisible()

  await page.goto(`${base}/results/findings/new`)
  await page.getByLabel('Short description').fill('Invented finding')
  await page.getByLabel('Area').selectOption({ label: 'Digestion' })
  await page.getByLabel('Follow-up').selectOption('needed')
  await page.getByLabel('When').fill('2020-01-01')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('alert')).toContainText('must be after the examination')
  await page.getByLabel('Date of the examination').fill('2019-12-01')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('heading', { name: 'Invented finding' })).toBeVisible()
  await page.goto(`${base}/risks`)
  await expect(page.getByRole('heading', { level: 1 })).toContainText('1 to clear up soon')

  await page.goto(`${base}/results`)
  await page.getByRole('button', { name: /^LDL cholesterol,/ }).last().click()
  await page.getByText('Personal target for this marker').click()
  await page.getByLabel('Range', { exact: true }).fill('< 160')
  await page.getByRole('button', { name: 'Save target' }).click()
  await expect(page.getByRole('button', { name: /^LDL cholesterol, .*151 mg\/dl, In range/ })).toBeVisible()
})

demo('texts, assistant and the test of the model', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/assistant`)
  await page.getByRole('button', { name: 'What should I ask at my next appointment?' }).click()
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByText('Values and findings behind this answer (2)')).toBeVisible()
  await page.getByRole('link', { name: '151 mg/dl' }).click()
  await expect(page.getByRole('heading', { name: 'LDL cholesterol' })).toBeVisible()

  await page.goto(`${base}/trends/marker/ldl_cholesterol`)
  await expect(page.getByText('Interpretations for Alex Sample')).toBeVisible()
  await page.getByRole('button', { name: 'Update: LDL cholesterol' }).last().click()
  await expect(page.getByText('Being written…')).toBeHidden()
  await expect(page.getByRole('img', { name: /^Chart of LDL cholesterol: 4 values/ })).toBeVisible()

  await page.goto('/settings/model')
  await page.getByRole('button', { name: 'Start the test' }).click()
  await expect(page.getByText('The model is ready.')).toBeVisible()
  const hint = page.getByText(/32768 or more is best/)
  await expect(hint).toBeVisible()
  await page.getByLabel('Context length of the model, in tokens').fill('40000')
  await expect(hint).toBeHidden()
  await page.getByLabel('Address').fill('https://api.example.com')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('This address is outside your home network')).toBeVisible()
})

demo('the holistic analysis: from the overview to its sources', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.getByRole('link', { name: 'Holistic Analysis: what could belong together?' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Holistic Analysis')
  await page.getByRole('button', { name: 'Start the analysis' }).click()
  await expect(page.getByRole('heading', { name: '3 possible connections' })).toBeVisible()
  await expect(page.getByText('Rather unlikely, but worth ruling out')).toBeVisible()
  await expect(page.getByText('(5.7 to 6.4 %*)')).toBeVisible()
  await page.getByRole('link', { name: 'Talk about this with the assistant' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('What would you like to know about “Holistic Analysis”?')
  await checkPage(page)
  await page.getByRole('button', { name: 'What should I clear up first?' }).click()
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page).toHaveURL(/\/assistant\/\w+$/)
  await expect(page.getByText(/^Values and findings behind this answer/)).toBeVisible()
  await expect(page.getByText('This conversation is about “Holistic Analysis”.')).toBeVisible()
  await page.getByRole('link', { name: 'Back to the analysis' }).click()
  await page.getByText(/^Values and findings behind this analysis/).click()
  await page.getByRole('link', { name: 'Open the finding “Kleine Zyste in der linken Niere”' }).click()
  await expect(page).toHaveURL(/results\/findings\//)
  await page.goto(`${base}/overview`)
  await expect(page.getByRole('link', { name: 'Holistic Analysis: 3 possible connections' })).toBeVisible()
  await page.goto(`${base}/risks`)
  await page.getByRole('navigation', { name: 'Views of the risks' }).getByRole('link', { name: 'Holistic Analysis' }).click()
  await expect(page.getByRole('heading', { name: 'The big picture' })).toBeVisible()
})

demo('a conversation about one risk', async ({ open }) => {
  const page = await open({ viewport: { width: 390, height: 780 } })
  const base = await signIn(page)
  await page.goto(`${base}/risks`)
  const link = page.getByRole('main').getByRole('link', { name: /LDL/ }).first()
  const name = await link.locator('strong').textContent()
  await link.click()
  await expect(page.getByRole('heading', { level: 2, name: name! })).toBeVisible()
  const risk = page.url()
  await page.getByRole('link', { name: 'Talk about this with the assistant' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(`What would you like to know about “${name}”?`)
  expect(await page.evaluate(() => scrollY)).toBe(0)
  await expect(page.getByLabel('What the assistant may use')).toBeHidden()
  await checkPage(page)
  await page.getByRole('button', { name: 'What could be behind this?' }).click()
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByText(/^Values and findings behind this answer/)).toBeVisible()
  await expect(page.getByText(`This conversation is about “${name}”.`)).toBeVisible()
  await checkPage(page)
  await page.getByRole('link', { name: 'Back to the risk' }).click()
  await expect(page).toHaveURL(risk)
  // Without the button, a conversation is about everything.
  await page.getByRole('banner').getByRole('link', { name: 'Assistant' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('What would you like to know?')
  await expect(page.getByRole('navigation', { name: 'Earlier conversations' }).getByText(name!)).toBeVisible()
  await expect(page.getByLabel('What the assistant may use')).toBeVisible()
})

demo('texts: why one was not written, and only about this person', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto('/settings/model')
  await page.getByLabel(/^Other model for texts|^Model for texts/).fill('missing-model')
  await expect(page.getByText('Something above is not saved yet.')).toBeVisible()
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await expect(page.getByText('Something above is not saved yet.')).toBeHidden()

  await page.goto(`${base}/overview`)
  const summary = page.getByRole('region', { name: 'Summary' })
  await summary.getByRole('button', { name: 'Update: Summary' }).click()
  await expect(summary.getByRole('alert').filter({ hasText: 'The last attempt did not work. The server does not know this model.' })).toBeVisible()
  await page.goto('/settings/model')
  await page.getByLabel(/^Other model for texts|^Model for texts/).fill('')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await page.goto(`${base}/overview`)
  await expect(summary.getByText('The last attempt did not work.')).toBeVisible()
  await summary.getByRole('button', { name: 'Update: Summary' }).click()
  await expect(summary.getByText('The last attempt did not work.')).toBeHidden()
  await expect(summary.getByRole('button', { name: 'Update: Summary' })).toBeVisible()

  // Another person has areas and summaries with the same names.
  const robin = await pagesOf(page, 'Robin Sample')
  await page.route('**/api/tasks', async (route) => {
    const answer = await route.fetch()
    const found = await answer.json()
    const like = found.tasks.find((one: { kind: string }) => one.kind === 'texts')
    found.tasks.unshift({ ...like, id: 'invented', state: 'running', person_id: base.replace('/p/', ''),
      done: 1, total: 3, finished_at: null, outcome: null, items: [['overall', ''], ['area', 'blood']] })
    await route.fulfill({ response: answer, json: found })
  })
  await page.goto(`${base}/overview`)
  await expect(summary.getByText('Being written…')).toBeVisible()
  await expect(page.getByText(/^Writing texts, 1 of 3 done/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toBeEnabled()
  await page.goto(`${robin}/reports`)
  await page.getByRole('link', { name: 'Review now' }).click()
  await page.getByRole('button', { name: 'All 8 are right' }).click()
  await page.getByRole('button', { name: 'Import 8 entries' }).click()
  await page.getByRole('link', { name: 'Go to the overview' }).click()
  await expect(summary.getByRole('button', { name: 'Write text: Summary' })).toBeVisible()
  await expect(page.getByText(/^Writing texts/)).toBeHidden()
})

demo('settings of the model: saved is shown, and a cloud has to be confirmed', async ({ open }) => {
  const page = await open()
  await signIn(page)
  await page.goto('/settings/model')
  const address = page.getByLabel('Address')
  const local = await address.inputValue()
  const save = page.getByRole('button', { name: 'Save', exact: true })
  // The box for the confirmation also appears if the models are asked for first.
  await address.fill('https://api.example.com')
  await page.getByRole('button', { name: 'Save and show models of this server' }).click()
  await expect(page.getByText('This address is outside your home network')).toBeVisible()
  await page.getByLabel(/^I agree/).check()
  // The confirmation is for one address only.
  await address.fill('https://other.example.com')
  await expect(page.getByText('This address is outside your home network')).toBeHidden()
  // Another address: the page says that it was saved, and shows what the server made of it.
  await address.fill('127.0.0.2:9')
  await save.click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await expect(address).toHaveValue('http://127.0.0.2:9/v1')
  await address.fill(local)
  await page.getByRole('button', { name: 'Save and show models of this server' }).click()
  await page.getByRole('button', { name: 'demo-model-small' }).click()
  await expect(page.getByText('Something above is not saved yet.')).toBeVisible()
  await save.click()
  await expect(page.getByText('Something above is not saved yet.')).toBeHidden()
  await expect(page.getByRole('button', { name: 'demo-model-small' })).toHaveAttribute('aria-pressed', 'true')
  // The context can be left out, entered and removed again.
  const context = page.getByLabel(/^Context length/)
  for (const tokens of ['32768', '']) {
    await context.fill(tokens)
    await expect(page.getByText('Something above is not saved yet.')).toBeVisible()
    await save.click()
    await expect(page.getByText('Something above is not saved yet.')).toBeHidden()
    await page.reload()
    await expect(context).toHaveValue(tokens)
  }
})

demo('the levels of thinking are those of the model', async ({ open }) => {
  const page = await open()
  await signIn(page)
  await page.goto('/settings/model')
  const level = page.getByLabel('Thinking level for texts and the assistant')
  const usual = page.getByText('The app does not know which levels this model has.')
  await expect(level.getByRole('option')).toHaveText(['As set in the program (Very high)', 'Very high', 'Medium', 'Low', 'Off'])
  await expect(usual).toBeHidden()
  await level.selectOption('Medium')
  await expect(page.getByText('Something above is not saved yet.')).toBeVisible()
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await page.reload()
  await expect(level).toHaveValue('medium')
  await checkPage(page)
  // The model for texts counts. This one does not say its levels.
  const texts = page.getByLabel(/^Other model for texts/)
  await texts.fill('demo-model-small')
  await expect(usual).toBeVisible()
  await expect(level.getByRole('option')).toHaveText(['As set in the program', 'Very high', 'High', 'Medium', 'Low', 'Off'])
  // A saved level stays, also if the model does not have it.
  await level.selectOption('High')
  await texts.fill('')
  await expect(level).toHaveValue('high')
  await expect(level.getByRole('option', { name: 'High (not offered by this model)' })).toBeAttached()
})

demo('units, single readings, own markers and conversations', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  // With the keyboard, the menu can be skipped.
  await page.goto(`${base}/overview`)
  await expect(page.getByRole('heading', { level: 1 })).toContainText('areas are notable')
  await page.getByRole('link', { name: 'Skip to content' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('main')).toBeFocused()

  // The unit belongs to the marker, unless a person typed another one.
  await page.goto(`${base}/results?add=1`)
  const marker = page.getByLabel('Marker', { exact: true })
  const unit = page.getByLabel('Unit', { exact: true })
  await marker.selectOption({ label: 'Potassium' })
  await expect(unit).toHaveValue('mmol/l')
  await marker.selectOption({ label: 'Hemoglobin' })
  await expect(unit).toHaveValue('g/dl')
  await unit.fill('g/l')
  await marker.selectOption({ label: 'Potassium' })
  await expect(unit).toHaveValue('g/l')

  // Several readings can be deleted one after the other.
  await page.goto(`${base}/results/pressure`)
  await page.getByText('All single readings (455)').click()
  const readings = page.getByRole('button', { name: /^Delete: / })
  await expect(readings).toHaveCount(100)
  await readings.nth(1).click()
  await expect(page.getByText('All single readings (454)')).toBeVisible()
  await expect(readings).toHaveCount(99)
  await readings.nth(1).click()
  await expect(readings).toHaveCount(98)
  await page.getByRole('button', { name: 'Show more' }).click()
  await expect(readings).toHaveCount(198)

  // A marker that was added here can be deleted again. Its values stay.
  await page.evaluate(async (path) => {
    const send = (method: string, url: string, body: object) => fetch(`/api${url}`, {
      method, headers: { 'Content-Type': 'application/json', 'X-Blutbild-Buddy': '1' }, body: JSON.stringify(body),
    }).then(async (one) => { if (!one.ok) throw new Error(await one.text()) })
    await send('PUT', '/admin/knowledge/markers/own_invented', { content: {
      id: 'own_invented', name: { de: 'Erfunden', en: 'Invented' }, area: 'other', results: ['number'] } })
    await send('POST', `${path}/results`, {
      marker_id: 'own_invented', name: '', value: '4', unit: '', range: '1-9', date: '2026-01-05' })
  }, base.replace('/p/', '/people/'))
  await page.goto('/settings/knowledge/markers/own_invented')
  await page.getByRole('button', { name: 'Delete marker' }).click()
  await checkPage(page)
  await page.getByRole('dialog').getByRole('button', { name: 'Delete marker' }).click()
  await expect(page).toHaveURL(/\/settings\/knowledge$/)
  await page.goto('/settings/knowledge/markers/potassium')
  await expect(page.getByLabel('Counts as current for months')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Delete marker' })).toHaveCount(0)
  await page.goto(`${base}/results/check`)
  await expect(page.getByRole('heading', { name: '1 marker the app does not know' })).toBeVisible()

  // A conversation is not deleted by one wrong tap.
  await page.goto(`${base}/assistant`)
  await page.getByRole('button', { name: 'What should I ask at my next appointment?' }).click()
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByText('Values and findings behind this answer (2)')).toBeVisible()
  await page.getByRole('button', { name: 'Delete conversation' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByText('Values and findings behind this answer (2)')).toBeVisible()
  await page.getByRole('button', { name: 'Delete conversation' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete conversation' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('What would you like to know?')
  await expect(page.getByRole('navigation', { name: 'Earlier conversations' }).getByRole('listitem')).toHaveCount(0)
})

demo('admins change the medical knowledge', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto('/settings/knowledge')
  await page.getByLabel('Search markers').fill('triglyc')
  await page.getByRole('link', { name: /^Triglycerides/ }).click()
  const months = page.getByLabel('Counts as current for months')
  await months.fill('0')
  await months.fill('24')
  await page.getByRole('button', { name: 'Save', exact: true }).first().click()
  await expect(page.getByText(/^Changed by Admin/)).toBeVisible()
  await page.getByText('Everything as text').click()
  const raw = page.getByLabel('Entry as JSON')
  await raw.fill((await raw.inputValue()).replace('"lipids"', '"nowhere"'))
  await page.getByRole('button', { name: 'Save', exact: true }).last().click()
  await expect(page.getByText(/^Unknown area/)).toBeVisible()
  await page.getByRole('button', { name: 'Use the version of the app' }).click()
  await expect(page.getByText('As in the medical knowledge of the app.')).toBeVisible()

  // Each range keeps its own numbers, and what is no number stops the saving.
  await page.goto('/settings/knowledge/markers/hemoglobin')
  const third = page.getByLabel('From', { exact: true }).nth(2)
  await expect(third).toHaveValue('12')
  await page.getByRole('button', { name: 'Remove range' }).nth(2).click()
  await expect(third).toHaveValue('11.8')
  await third.fill('a lot')
  await page.getByRole('button', { name: 'Save', exact: true }).first().click()
  await expect(page.getByText('Please enter a number.')).toBeVisible()
  await expect(page.getByText('As in the medical knowledge of the app.')).toBeVisible()
  await third.fill('11.9')
  await page.getByRole('button', { name: 'Save', exact: true }).first().click()
  await expect(page.getByText(/^Changed by Admin/)).toBeVisible()
  await expect(third).toHaveValue('11.9')
  await page.getByRole('button', { name: 'Use the version of the app' }).click()
  await expect(page.getByText('As in the medical knowledge of the app.')).toBeVisible()

  await page.goto(`${base}/overview`)
  await expect(page.getByRole('heading', { level: 1 })).toContainText('2 areas are notable')
})

demo('blood pressure: import, unknown headings, averages, removal', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const file = (name: string, text: string) => ({ name, mimeType: 'text/csv', buffer: Buffer.from(text) })
  await page.goto(`${base}/trends/pressure`)
  await expect(page.getByRole('row', { name: /^Last 12 months/ })).toBeVisible()
  await expect(page.getByRole('row', { name: /^Everything/ })).toBeVisible()
  await page.getByRole('link', { name: 'Single readings and import' }).click()
  await expect(page.getByText(/^Average, last 30 days: \d+\/\d+ mmHg/)).toBeVisible()

  // Known headings: nothing to ask.
  await page.getByTestId('readings').setInputFiles(file('omron.csv',
    'Date,Time,Systolic (mmHg),Diastolic (mmHg),Pulse (bpm)\n02 Feb 2024,07:10,128,82,64\n02 Feb 2024,20:10,900,82,64\n'))
  await expect(page.getByText(/^1 reading, 2 February 2024 to 2 February 2024/)).toBeVisible()
  await page.getByText('1 row is left out').click()
  await expect(page.getByText('Row 3: The numbers cannot be read.').or(page.getByText('Row 3: These values are not possible.'))).toBeVisible()
  await page.getByRole('button', { name: 'Save 1 reading' }).click()
  await expect(page.getByText('1 reading saved.')).toBeVisible()
  await expect(page.getByText('All single readings (456)')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Choose a file' })).toBeEnabled()

  // Unknown headings: the language model says what they mean, and a person can change it.
  await page.getByTestId('readings').setInputFiles(file('outro.csv',
    'Quando;Batida;Alta;Baixa\n05.03.2024;61;131;84\n06.03.2024;62;129;81\n'))
  await expect(page.getByText('The language model worked out the columns.')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByLabel('Content of “Alta”')).toHaveValue('systolic')
  await expect(page.getByText(/Average: 130\/83, Pulse 62/)).toBeVisible()
  await checkPage(page)
  await expect(page.getByLabel('Content of “Batida”')).toBeEnabled()
  await page.getByLabel('Content of “Batida”').selectOption('Not used')
  await expect(page.getByText(/Average: 130\/83$/)).toBeVisible()
  await page.getByRole('button', { name: 'Save 2 readings' }).click()
  await expect(page.getByText('2 readings saved.')).toBeVisible()

  await page.getByRole('button', { name: 'Remove: outro.csv' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Remove' }).click()
  await expect(page.getByText('All single readings (456)')).toBeVisible()
  await page.getByText('All single readings (456)').click()
  await expect(page.getByRole('button', { name: /^Delete: / }).first()).toBeVisible()

  // "Upload report" takes tables as well, and opens them here one after the other.
  await page.goto(`${base}/overview`)
  await expect(page.getByTestId('upload')).toHaveAttribute('accept', /\.csv.*\.xlsx/)
  await page.getByTestId('upload').setInputFiles([
    // Windows calls CSV files like this if Excel is installed.
    { ...file('one.csv', 'Date,Time,Systolic,Diastolic,Pulse\n02 Feb 2023,07:10,121,81,64\n'), mimeType: 'application/vnd.ms-excel' },
    file('two.csv', 'Date,Time,Systolic,Diastolic,Pulse\n03 Feb 2023,07:10,122,82,64\n')])
  await expect(page).toHaveURL(/results\/pressure$/)
  await expect(page.getByText(/Average: 121\/81/)).toBeVisible()
  await page.getByRole('button', { name: 'Save 1 reading' }).click()
  await expect(page.getByText(/Average: 122\/82/)).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByText('All single readings (457)')).toBeVisible()

  // Blood glucose has its own import, and a broken file does not hold up the others.
  await page.goto(`${base}/overview`)
  await page.getByTestId('upload').setInputFiles([
    file('meter.csv', 'Date,Time,Glucose (mg/dl)\n02 Feb 2023,07:10,98\n'),
    file('broken.csv', 'nothing'),
    file('three.csv', 'Date,Time,Systolic,Diastolic,Pulse\n04 Feb 2023,07:10,123,83,64\n')])
  await expect(page).toHaveURL(/results\/glucose$/)
  await expect(page.getByRole('button', { name: 'Save 1 reading' })).toBeVisible()
  await expect(page.getByText('2 more files belong to another import.')).toBeVisible()
  await checkPage(page)
  await page.getByRole('button', { name: 'Save 1 reading' }).click()
  await expect(page.getByText('1 reading saved.')).toBeVisible()
  await page.getByRole('link', { name: 'Import blood pressure readings' }).click()
  await expect(page.getByText('This is no table that can be read.')).toBeVisible()
  await page.getByRole('button', { name: 'Go on with the next file' }).click()
  await expect(page.getByText(/Average: 123\/83/)).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()

  // What was deleted here stays out, and a clock that was set differently is recognized.
  await page.goto(`${base}/results/pressure`)
  const choose = async (name: string, hour: number) => {
    await expect(page.getByRole('button', { name: 'Choose a file' })).toBeEnabled()
    await page.getByTestId('readings').setInputFiles(file(name,
      'Date,Time,Systolic,Diastolic,Pulse\n' + [1, 2, 3].map((one) => `0${one} Mar 2022,0${hour}:10,12${one},8${one},64\n`).join('')))
  }
  await choose('march.csv', 7)
  await page.getByRole('button', { name: 'Save 3 readings' }).click()
  await expect(page.getByText('3 readings saved.')).toBeVisible()
  await choose('march-utc.csv', 6)
  const shifted = page.getByLabel(/^3 readings are the same as saved ones, only 1 hour earlier/)
  await expect(shifted).toHaveValue('skip')
  await expect(page.getByRole('button', { name: 'Nothing new to save' })).toBeDisabled()
  await checkPage(page)
  await shifted.selectOption({ label: 'They are other readings, save them too' })
  await expect(page.getByRole('button', { name: 'Save 3 readings' })).toBeEnabled()
  await page.getByRole('button', { name: 'Cancel' }).click()
  await page.getByText('All single readings (460)').click()
  const last = page.getByRole('button', { name: /^Delete: .*122\/82/ })
  // The button is gone after the last page, so wait for either of them.
  const more = page.getByRole('button', { name: /more/i })
  await expect(async () => {
    if (!(await last.count())) await more.click({ timeout: 500 })
    await expect(last.first()).toBeVisible({ timeout: 500 })
  }).toPass()
  await last.first().click()
  await expect(page.getByText('All single readings (459)')).toBeVisible()
  await choose('march.csv', 7)
  const deleted = page.getByLabel('1 reading was deleted here before.')
  await expect(deleted).toHaveValue('skip')
  await deleted.selectOption({ label: 'Save them again' })
  await page.getByRole('button', { name: 'Save 1 reading' }).click()
  await expect(page.getByText('All single readings (460)')).toBeVisible()

  // The averages belong to the heart.
  await page.goto(`${base}/overview?area=heart`)
  await page.getByRole('link', { name: 'Open blood pressure and pulse' }).click()
  await expect(page).toHaveURL(/trends\/pressure$/)
})

demo('antibodies belong to the immune system, and names nobody knows are not overlooked', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.evaluate(async (path) => {
    const date = new Date().toLocaleDateString('sv')
    for (const [marker_id, name, value, range] of [
      ['borrelia_igg', '', '4', '<10'], [null, 'Anti-Invented Ig', '0.4', '0.8-1.1'],
      [null, 'Invented enzyme', '30', '3-10'], ['diamine_oxidase', '', '30', '3-10'],
    ]) {
      const done = await fetch(`/api${path}/results`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Blutbild-Buddy': '1' },
        body: JSON.stringify({ marker_id, name, value, unit: 'U/ml', range, date }),
      })
      if (!done.ok) throw new Error(await done.text())
    }
  }, base.replace('/p/', '/people/'))
  await page.goto(`${base}/overview?area=immunity`)
  await expect(page.getByRole('button', { name: /^Borrelia antibodies IgG Not judged by this app/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /^Anti-Invented Ig Not judged: for antibodies/ })).toBeVisible()
  // The demo has old CRP values, so this area is outdated. Only names that nobody knows are not judged.
  await expect(page.getByRole('region', { name: 'Unclear' }).getByRole('button', { name: /^Other Not judged$/ })).toBeVisible()
  await expect(page.getByRole('region', { name: 'No data' }).getByRole('button', { name: /^Hormones No data$/ })).toBeVisible()
  await page.goto(`${base}/overview?area=digestion`)
  await expect(page.getByRole('button', { name: /^Diamine oxidase .*Above range, but only low values count/ })).toBeVisible()
  await page.goto(`${base}/overview?area=other`)
  await expect(page.getByText('The app does not know the names of these results')).toBeVisible()
  await expect(page.getByText(/leaves them out of the status: Invented enzyme\.$/)).toBeVisible()
  await checkPage(page)
})

for (const [name, options] of [
  ['desktop, English, dark', { viewport: { width: 1280, height: 900 } }],
  ['phone, German, light', { ...devices['iPhone SE'], locale: 'de-DE', colorScheme: 'light' }],
] as const) {
  demo(`everything that only the AI has checked, in one list: ${name}`, async ({ open }) => {
    const { defaultBrowserType: _, ...rest } = { defaultBrowserType: '', ...options }
    const page = await open(rest)
    const base = await signIn(page)
    const german = name.includes('German')
    const say = (en: string, de: string) => (german ? de : en)
    const picture = await page.screenshot({ clip: { x: 0, y: 0, width: 150, height: 540 } })
    await uploadReport(page, { name: 'letter.png', mimeType: 'image/png', buffer: picture })
    await page.goto(`${base}/reports`)
    await page.getByRole('button', { name: say('Start AI review of all', 'KI-Prüfung für alle starten') }).click()
    await expect(page.getByText(say('entries count without your confirmation', 'Einträge zählen ohne deine Bestätigung'))).toHaveCount(2)
    await page.goto(`${base}/results`)
    const link = page.getByRole('link', { name: say('Review AI values', 'KI-Werte prüfen') })
    await expect(link).toBeVisible()
    await checkPage(page)
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/ai-list-link-${say('en', 'de')}.png` })
    await page.goto(`${base}/reports`)
    await link.click()
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(say('Review AI values', 'KI-Werte prüfen'))
    const cards = page.getByRole('main').locator('li[data-open-card]')
    await expect(cards.first()).toBeVisible()
    const all = await cards.count()
    const left = (count: number) => expect(page.getByText(say(`${count} of ${all} left`, `Noch ${count} von ${all}`), { exact: true })).toBeVisible()
    await left(all)

    // From the PDF the row itself, with the value marked. A photo is shown as a whole.
    const part = page.getByRole('region', { name: say('Part of the report: Creatinine', 'Ausschnitt aus dem Bericht: Kreatinin'), exact: true })
    await expect(part).toBeVisible()
    await expect(page.getByText(say('In photos and scans', 'In Fotos und Scans'))).toHaveCount(1)
    await page.waitForLoadState('networkidle')
    await checkPage(page)
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/ai-list-${say('en', 'de')}.png`, fullPage: true })

    const right = say('It is right', 'Stimmt so')
    await page.getByRole('button', { name: new RegExp(`^${right}: ${say('Creatinine', 'Kreatinin')}`) }).click()
    await left(all - 1)
    // Corrected without leaving the list.
    await page.getByRole('button', { name: new RegExp(`^${say('Correct: Magnesium', 'Korrigieren: Magnesium')}`) }).click()
    await page.getByLabel(say('Value', 'Wert'), { exact: true }).fill(say('0.87', '0,87'))
    await checkPage(page)
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/ai-list-form-${say('en', 'de')}.png` })
    await page.getByRole('button', { name: say('Save correction', 'Korrektur speichern') }).click()
    await left(all - 2)
    // Left out: a value, and a finding.
    const leaveOut = (what: RegExp) => page.getByRole('button', { name: what }).click()
    await leaveOut(german ? /^Nicht verwenden: Harnsäure/ : /^Leave out: Uric acid/)
    await left(all - 3)
    await leaveOut(german ? /^Nicht verwenden: Leichte Fettleber/ : /^Leave out: Leichte Fettleber/)
    await left(all - 4)
    await checkPage(page)

    // The next visit only shows the rest, and the values are what was said here.
    await page.goto(`${base}/results/ai`)
    await expect(cards).toHaveCount(all - 4)
    const saved = await page.evaluate((path) => fetch(`/api${path}/results`).then((one) => one.json()), base.replace('/p/', '/people/'))
    const newest = (marker: string) => saved.results.filter((one: { marker_id: string }) => one.marker_id === marker).at(-1)
    expect(newest('creatinine')).toMatchObject({ ai: false, used: true })
    expect(newest('magnesium')).toMatchObject({ ai: false, value: 0.87, corrected: true })
    expect(newest('uric_acid')).toMatchObject({ ai: false, used: false })
    expect(saved.findings.some((one: { title: string }) => one.title.startsWith('Leichte Fettleber'))).toBe(false)
    while (await cards.count()) {
      const count = await cards.count()
      await cards.first().getByRole('button', { name: new RegExp(`^${right}`) }).click()
      await expect(cards).toHaveCount(count - 1)
    }
    await expect(page.getByText(say('Everything is reviewed', 'Alles geprüft'))).toBeVisible()
    await page.getByRole('link', { name: say('Back to the data', 'Zurück zu den Daten') }).last().click()
    await expect(link).toBeHidden()
  })
}

demo('one answer for the same name, and one list for all findings', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  // Any narrow picture: the pretend model copies a letter.
  const picture = await page.screenshot({ clip: { x: 0, y: 0, width: 200, height: 700 } })
  await uploadReport(page, { name: 'letter.png', mimeType: 'image/png', buffer: picture })
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: /^Review.*11 March 2024/ }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('3 questions are left')
  await expect(page.getByText('You only answer this once')).toBeVisible()
  await page.getByRole('button', { name: 'Correct as read' }).click()
  // The second sample has the same name, so the next question is the list.
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('1 question is left')
  await expect(page.getByRole('heading', { name: '3 findings in words' })).toBeVisible()
  await expect(page.getByText('Asks for a check-up or another examination')).toHaveCount(1)
  await page.getByRole('checkbox', { name: /^Sonographie/ }).uncheck()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/findings-list.png`, fullPage: true })
  // One of them alone, with all its details, and back to the list.
  await page.getByRole('button', { name: /^Change: Leichte Fettleber/ }).click()
  await expect(page.getByText('Question 3 of 3', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Import this finding' }).click()
  await expect(page.getByRole('heading', { name: '3 findings in words' })).toBeVisible()
  await page.getByRole('checkbox', { name: /^Sonographie/ }).uncheck()
  await page.getByRole('button', { name: 'Import 1 of 2 findings' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')
  await page.getByRole('button', { name: 'Import 6 entries' }).click()
  await expect(page.getByText('6 entries saved.')).toBeVisible()
})

demo('the AI answers the review, and a person has the last word', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const picture = await page.screenshot({ clip: { x: 0, y: 0, width: 200, height: 700 } })
  await uploadReport(page, { name: 'letter.png', mimeType: 'image/png', buffer: picture })
  await page.goto(`${base}/reports`)
  await expect(page.getByRole('heading', { name: 'Let the AI review 5 questions in 2 reports' })).toBeVisible()
  await checkPage(page)
  await page.getByRole('button', { name: 'Start AI review of all' }).click()
  await expect(page.getByText('entries count without your confirmation')).toHaveCount(2)
  await expect(page.getByText('What the AI review has answered already counts.')).toBeVisible()
  await expect(page.getByRole('button', { name: /^Start AI review/ })).toBeHidden()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/ai-reports.png`, fullPage: true })

  // Everything in the letter was clear. Each answer can be confirmed or changed.
  await page.getByRole('link', { name: /^Review: 11 March 2024/ }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Nothing is left to answer')
  await expect(page.getByRole('heading', { name: '5 entries are answered by the AI' })).toBeVisible()
  await expect(page.getByText('7 entries of this report already count')).toBeVisible()
  await page.getByRole('button', { name: /^Leichte Fettleber/ }).click()
  await expect(page.getByText('Answered by the AI', { exact: true })).toBeVisible()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/ai-review.png`, fullPage: true })
  await page.getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect(page.getByRole('heading', { name: '4 entries are answered by the AI' })).toBeVisible()
  // On to the next answer of the AI. Taken back, it is a question again and does not count.
  await expect(page.getByRole('heading', { level: 2, name: /^Wir empfehlen eine Kontrolle/ })).toBeVisible()
  await page.getByRole('button', { name: 'Change answer' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('1 question is left')
  await expect(page.getByText('5 entries of this report already count')).toBeVisible()
  await page.getByRole('button', { name: 'Don’t import' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Nothing is left to answer')

  // The values are marked everywhere until a person confirms them.
  await page.goto(`${base}/results`)
  await page.getByRole('button', { name: /^Only read by the AI/ }).click()
  await expect(page.getByText('AI: only read by the AI')).toBeVisible()
  await page.getByRole('button', { name: /^Mustermarker, 11 March 2024.*only read by the AI/ }).click()
  await expect(page.getByText('You have not confirmed it yet.')).toBeVisible()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/ai-results.png`, fullPage: true })
  await page.getByRole('button', { name: 'It is right' }).click()
  await expect(page.getByText('You have not confirmed it yet.')).toBeHidden()
  await page.goto(`${base}/doctor`)
  await expect(page.getByText('Values marked with “AI” were only read by a language model')).toBeVisible()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/ai-doctor.png`, fullPage: true })

  // A fixed rule speaks against the other value, so it is still a question.
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: /^Review: / }).first().click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('1 question is left')
  await expect(page.getByText('It read the same, but a fixed rule still speaks against it.')).toBeVisible()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/ai-open.png`, fullPage: true })
  await page.getByRole('button', { name: 'Undo the AI review' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Undo the AI review' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('2 questions are left')
  await expect(page.getByText('Nothing is imported before you finish the review.')).toBeVisible()

  // And for one report alone, on a phone, in German and light.
  const phone = await open({ ...devices['iPhone SE'], locale: 'de-DE', colorScheme: 'light' })
  await signIn(phone)
  await phone.goto(new URL(page.url()).pathname)
  await phone.getByRole('button', { name: 'KI-Prüfung starten' }).click()
  await expect(phone.getByRole('heading', { name: 'Die KI hat 1 Eintrag beantwortet' })).toBeVisible()
  await checkPage(phone)
  if (SHOTS) await phone.screenshot({ path: `${SHOTS}/ai-phone.png`, fullPage: true })
  await phone.getByRole('button', { name: /Muskelwerte/ }).click()
  await expect(phone.getByText('Von der KI beantwortet', { exact: true })).toBeVisible()
  await checkPage(phone)
  if (SHOTS) await phone.screenshot({ path: `${SHOTS}/ai-phone-answer.png` })
})

demo('two samples of one day in one report', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  // Any wide picture: the pretend model copies a sheet with two columns of the same day.
  const picture = await page.screenshot({ clip: { x: 0, y: 0, width: 900, height: 500 } })
  await uploadReport(page, { name: 'sheet.png', mimeType: 'image/png', buffer: picture })
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: /^Review.*9 June 2026/ }).click()
  // One question about the times, and none about each value.
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('1 question is left')
  await expect(page.getByRole('heading', { name: 'Arterial or venous blood?' })).toBeVisible()
  await expect(page.getByText('The report has several columns with values for the same day.')).toBeVisible()
  await expect(page.getByText('The report calls this sample venous blood.')).toHaveCount(2)
  await expect(page.getByText('The printed ranges are meant for arterial blood.')).toHaveCount(2)
  await expect(page.getByText('Measured results: 09.06.2026; 09.06.2026')).toBeVisible()
  await expect(page.getByText('Reference range: Referenzbereich')).toBeVisible()
  await page.getByLabel(/^Time of sample 1/).fill('08:10')
  await page.getByLabel(/^Time of sample 2/).fill('14:30')
  await page.getByLabel(/^What kind of blood/).first().selectOption({ label: 'Venous: do not judge the oxygen' })
  // Without an answer for the second one, nothing is saved.
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Arterial or venous blood?' })).toBeVisible()
  await page.getByLabel(/^What kind of blood/).last().selectOption({ label: 'Venous: do not judge the oxygen' })
  await checkPage(page)
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')
  await expect(page.getByRole('button', { name: /pH \(blood\).*14:30/ })).toBeVisible()
  await page.getByRole('button', { name: 'Import 10 entries' }).click()
  await expect(page.getByText('10 entries saved.')).toBeVisible()

  // Two columns in the table, and the later sample decides.
  await page.goto(`${base}/results`)
  await expect(page.getByRole('columnheader', { name: '09/06/2026 08:10' })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: '09/06/2026 14:30' })).toBeVisible()
  await checkPage(page)
  await page.getByRole('button', { name: /^Lactate.*14:30: 1.4 mmol\/l, In range/ }).click()
  await expect(page.getByLabel('Time of the sample')).toHaveValue('14:30')
  await page.goto(`${base}/results/check`)
  await expect(page.getByText('Nothing stands out in the saved values.')).toBeVisible()
  await page.goto(`${base}/risks`)
  await expect(page.getByRole('link', { name: /Lactate|Oxygen/ })).toHaveCount(0)
})

demo('a column with earlier results and no date', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  // A square picture: the pretend model copies new results beside a column "Vorwert".
  const picture = await page.screenshot({ clip: { x: 0, y: 0, width: 600, height: 600 } })
  await uploadReport(page, { name: 'beside.png', mimeType: 'image/png', buffer: picture })
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: /^Review.*11 May 2026/ }).click()
  // One question for the column, and none about each value.
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('1 question is left')
  await expect(page.getByRole('heading', { name: 'What day is this column from?' })).toBeVisible()
  await expect(page.getByText('Kalium: 4,0; Natrium: 139; Harnsäure: 6,4')).toBeVisible()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/column-computer.png` })
  const phone = await open({ viewport: { width: 390, height: 844 }, locale: 'de-DE', deviceScaleFactor: 2 })
  await signIn(phone)
  await phone.goto(new URL(page.url()).pathname)
  await expect(phone.getByRole('heading', { name: 'Von wann ist diese Spalte?' })).toBeVisible()
  await checkPage(phone)
  if (SHOTS) await phone.screenshot({ path: `${SHOTS}/column-phone.png`, fullPage: true })
  // Without the day, nothing is saved.
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('1 question is left')
  await page.getByLabel('Date of the column “Vorwert”').fill('2025-11-03')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')
  await page.getByRole('button', { name: 'Import 6 entries' }).click()
  await expect(page.getByText('6 entries saved.')).toBeVisible()
  await page.goto(`${base}/results`)
  await expect(page.getByRole('columnheader', { name: '03/11/2025' })).toBeVisible()
})

demo('a wide screen: two halves on the overview, and more room on the other pages', async ({ open }) => {
  const page = await open({ viewport: { width: 2560, height: 1300 } })
  const base = await signIn(page)
  const added = await page.evaluate(async (path) => {
    const answers = await Promise.all([...Array(12).keys()].map((index) => fetch(`${path}/findings`, {
      method: 'POST', headers: { 'content-type': 'application/json', 'x-blutbild-buddy': '1' },
      body: JSON.stringify({ date: `2025-01-${10 + index}`, title: `Invented finding ${index + 1}`, quote: 'Nothing unusual, as invented for this test.', area: 'lipids' }),
    })))
    return answers.every((one) => one.ok)
  }, base.replace('/p/', '/api/people/'))
  expect(added).toBe(true)
  await page.goto(`${base}/overview?area=lipids`)
  const details = page.getByRole('region', { name: 'Selected area' })
  const frame = page.locator('div:has(> [data-list])')
  const place = async (one: typeof frame) => (await one.boundingBox())!
  const finding = details.getByText(/^Invented finding \d+$/)
  await expect(finding).toHaveCount(5)
  await expect(finding.first()).toHaveText('Invented finding 12')

  const [left, right] = [await place(frame), await place(details)]
  expect(Math.abs(left.width - right.width)).toBeLessThan(2)
  expect(Math.abs(left.y - right.y)).toBeLessThan(2)
  expect(left.width + right.width).toBeGreaterThan(2000)
  // The findings stand beside the values.
  expect((await place(details.getByRole('heading', { name: 'Findings' }))).x).toBeGreaterThan(right.x + right.width / 2)
  // The body is in the middle of its part, and its label does not leave the frame.
  const [body, label] = [await place(frame.locator('svg use[stroke]').first()), await place(frame.locator('svg text').first())]
  const side = await place(frame.locator('[data-list] + div'))
  expect(Math.abs(body.x + body.width / 2 - side.x - side.width / 2)).toBeLessThan(3)
  expect(label.x + label.width).toBeLessThan(left.x + left.width)
  await checkPage(page)

  // The frame stays in view beside long details, unless it is higher than the window.
  await details.getByRole('button', { name: 'Show all 12 findings' }).click()
  await expect(finding).toHaveCount(12)
  await page.setViewportSize({ width: 2560, height: 1000 })
  await page.evaluate(() => scrollTo(0, 500))
  await expect.poll(async () => Math.round((await place(frame)).y)).toBe(16)
  await page.setViewportSize({ width: 2560, height: 700 })
  await page.evaluate(() => scrollTo(0, 500))
  await expect.poll(async () => (await place(frame)).y).toBeLessThan(0)

  // With one pixel less there is no room for two halves, and the details take the place of the list.
  await page.setViewportSize({ width: 1152, height: 900 })
  await expect(frame).toBeVisible()
  await expect(details).toBeVisible()
  await checkPage(page)
  await page.setViewportSize({ width: 1151, height: 900 })
  await expect(frame).toBeHidden()
  await expect(details).toBeVisible()

  await page.setViewportSize({ width: 2560, height: 1300 })
  for (const path of ['trends', 'trends/pressure', 'risks', 'results', 'results/pressure', 'reports']) {
    await page.goto(`${base}/${path}`)
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    expect((await place(page.getByRole('main'))).width).toBe(2240)
    await checkPage(page)
  }
  await page.goto(`${base}/assistant`)
  expect((await place(page.getByRole('main'))).width).toBe(1296)
})

demo('two samples that were read with the same values', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  // A very wide picture: the pretend model writes the first sample down twice.
  const picture = await page.screenshot({ clip: { x: 0, y: 0, width: 1200, height: 300 } })
  await uploadReport(page, { name: 'sheet.png', mimeType: 'image/png', buffer: picture })
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: /^Review.*9 June 2026/ }).click()
  await expect(page.getByRole('heading', { name: 'Two samples with the same values' })).toBeVisible()
  await expect(page.getByText(/^On page 1, two samples have the same numbers/)).toBeVisible()
  await expect(page.getByRole('button', { name: /^Import/ })).toBeDisabled()
  for (const [name, value] of [['PH', '7.40'], ['PCO2', '41.5'], ['Laktat', '1,4']] as const) {
    const field = page.getByLabel(`${name}, Sample 2`)
    await expect(field).toHaveValue(await page.getByLabel(`${name}, Sample 1`).inputValue())
    await field.fill(value)
  }
  for (const width of [390, 1280]) {
    await page.setViewportSize({ width, height: 900 })
    await checkPage(page)
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/twins-${width}.png`, fullPage: true })
  }
  await page.getByLabel(/^Time of sample 1/).fill('08:10')
  await page.getByLabel(/^Time of sample 2/).fill('14:30')
  for (const kind of await page.getByLabel(/^What kind of blood/).all())
    await kind.selectOption({ label: 'Venous: do not judge the oxygen' })
  await page.getByRole('button', { name: 'I have compared them' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')
  await page.getByRole('button', { name: 'Import 10 entries' }).click()
  await expect(page.getByText('10 entries saved.')).toBeVisible()
  await page.goto(`${base}/results`)
  await expect(page.getByRole('button', { name: /^Lactate.*08:10: 2.6 mmol/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /^Lactate.*14:30: 1.4 mmol/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /^pH \(blood\).*14:30: 7.40/ })).toBeVisible()
})

demo('one sample in two reports with different dates', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  // Any upright picture: the pretend model always copies the same page.
  const upload = async (height: number) => {
    const picture = await page.screenshot({ clip: { x: 0, y: 0, width: 400, height } })
    await uploadReport(page, { name: `page-${height}.png`, mimeType: 'image/png', buffer: picture })
    await page.goto(`${base}/reports`)
    await page.getByRole('link', { name: /^Review.*2 May 2024/ }).click()
  }
  await upload(600)
  await page.getByRole('button', { name: 'Yes, it belongs to Alex Sample' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')
  await page.getByRole('button', { name: /^Import \d+ entries/ }).click()
  await expect(page.getByText(/entries saved\./)).toBeVisible()
  const values = async () => ((await (await page.request.get(`/api/people/${base.split('/')[2]}/results`)).json()).results as unknown[]).length
  const before = await values()

  await upload(601)
  await page.getByLabel('Date', { exact: true }).fill('2024-05-10')
  await page.getByRole('button', { name: 'Yes, it belongs to Alex Sample' }).click()
  await expect(page.getByRole('heading', { name: 'The same sample as in another report?' })).toBeVisible()
  await expect(page.getByText(/values are the same as in “page-600.png”.*here it is 10 May 2024, there it is 2 May 2024/)).toBeVisible()
  await expect(page.getByRole('button', { name: /^Import/ })).toBeDisabled()
  for (const width of [390, 1280]) {
    await page.setViewportSize({ width, height: 900 })
    await checkPage(page)
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/same-${width}.png`, fullPage: true })
  }
  await page.getByRole('button', { name: 'Two different samples' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')
  // Another day is another question. This time it is one sample.
  await page.getByRole('button', { name: 'Change answer' }).click()
  await page.getByLabel('Date', { exact: true }).fill('2024-05-11')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await page.getByRole('button', { name: 'One sample, from 2 May 2024' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Ready to import')
  await page.getByRole('button', { name: 'Import 0 entries' }).click()
  await expect(page.getByRole('link', { name: 'Go to the overview' })).toBeVisible()
  expect(await values()).toBe(before)
})

demo('a sample with a date that cannot be right', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const picture = await page.screenshot({ clip: { x: 0, y: 0, width: 900, height: 500 } })
  // The sheet is from June 2026. For somebody born later, that is a reading error.
  expect((await page.request.patch(`/api/people/${base.split('/')[2]}`, {
    headers: { 'x-blutbild-buddy': '1' }, data: { birth_date: '2026-07-01' },
  })).ok()).toBe(true)
  await page.reload()
  await uploadReport(page, { name: 'sheet.png', mimeType: 'image/png', buffer: picture })
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: /^Review.*sheet/ }).click()
  await expect(page.getByText('The date of at least one sample is in the future or before the date of birth.')).toBeVisible()
  await expect(page.getByText('Read as 9 June 2026')).toHaveCount(2)
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/odd.png`, fullPage: true })
})

demo('accept all suggestions of a report at once', async ({ open }) => {
  const { defaultBrowserType: _, ...phone } = devices['iPhone 13']
  const page = await open(phone)
  const base = await signIn(page)
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: 'Review now' }).click()
  await page.getByRole('button', { name: 'Accept all suggestions' }).click()
  const dialog = page.getByRole('dialog', { name: 'Accept 2 suggestions without checking them?' })
  await expect(dialog.getByText('This is a shortcut and not recommended')).toBeVisible()
  await expect(dialog.getByText('Nothing is imported yet')).toBeVisible()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/accept-all-phone.png` })
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('2 questions are left')
  await page.getByRole('button', { name: 'Accept all suggestions' }).click()
  await dialog.getByRole('button', { name: 'Accept 2 suggestions' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Ready to import' })).toBeInViewport()
  await expect(page.getByRole('button', { name: 'Accept all suggestions' })).toBeHidden()
  await expect(page.getByText('suggestion accepted, not checked').first()).toBeVisible()
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/accept-all-done.png`, fullPage: true })
  await page.getByRole('button', { name: /^Import 7/ }).click()
  // Nobody has checked these, so the mark stays.
  await expect(page.getByRole('link', { name: 'Go to the overview' })).toBeVisible()
  await page.goto(`${base}/results`)
  await expect(page.getByRole('button', { name: /^Only read by the AI/ })).toBeVisible()
  await checkPage(page)
  // And they wait in the list of everything that no person has confirmed.
  await page.getByRole('link', { name: 'Review AI values' }).click()
  const cards = page.getByRole('main').locator('li[data-open-card]')
  await expect(cards.first()).toBeVisible()
  const all = await cards.count()
  await page.getByRole('button', { name: /^It is right: / }).first().click()
  await expect(page.getByText(`${all - 1} of ${all} left`, { exact: true })).toBeVisible()
})

test('without a language model: enter the values of a report by hand', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  await page.getByRole('link', { name: 'Upload the first report' }).click()
  const picture = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
    'base64')
  await page.getByTestId('upload').setInputFiles(
    { name: 'scan.png', mimeType: 'image/png', buffer: picture })
  await page.getByRole('button', { name: 'Enter values by hand' }).click()
  await page.getByRole('link', { name: /^Review: scan.png/ }).click()
  await expect(page.getByText('No date was found.')).toBeVisible()
  await page.getByLabel('Date', { exact: true }).fill('2026-01-05')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await page.getByRole('button', { name: 'Add a missing value' }).click()
  await page.getByLabel('Marker', { exact: true }).selectOption({ label: 'Potassium' })
  await page.getByLabel('Value', { exact: true }).fill('4,4')
  await page.getByLabel('Range as printed').fill('3,5 - 5,1')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await page.getByRole('button', { name: 'Import 1 entry' }).click()
  await page.getByRole('link', { name: 'Go to the overview' }).click()
  await expect(page.getByRole('button', { name: /^Kidneys and electrolytes/ })).toBeVisible()

  // The same file again.
  await page.getByTestId('upload').setInputFiles(
    { name: 'again.png', mimeType: 'image/png', buffer: picture })
  await page.getByRole('link', { name: 'Reports', exact: true }).click()
  await expect(page.getByText('This file was uploaded already.')).toBeVisible()
})

test('waiting uploads end when signing out', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  await page.getByRole('link', { name: 'Upload the first report' }).click()
  const sent: string[] = []
  const broken: string[] = []
  await page.route('**/reports?name=*', (route) => { sent.push(route.request().url()) }) // never answered
  page.on('requestfailed', (request) => broken.push(request.url()))
  await page.getByTestId('upload').setInputFiles(['one.png', 'two.png'].map((name) => (
    { name, mimeType: 'image/png', buffer: Buffer.from(name) })))
  await expect.poll(() => sent.length).toBe(1)
  // Without loading the page again, as a click does.
  await page.getByRole('button', { name: /^Person: Alex Sample/ }).click()
  await page.getByRole('menuitem', { name: /^Sign out/ }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Sign in')
  await expect.poll(() => broken.filter((url) => url.includes('one.png')).length).toBe(1)
  await page.getByLabel('Name').fill('Admin')
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { level: 1 })).not.toHaveText('Sign in')
  await page.waitForTimeout(500)
  expect(sent).toHaveLength(1)
})

demo('a corrected range is checked again at once', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const added = await page.request.post(`/api/people/${base.split('/')[2]}/results`, {
    headers: { 'x-blutbild-buddy': '1' },
    data: { marker_id: 'potassium', value: '4.1', unit: 'mmol/l', range: '35 - 51', date: new Date().toISOString().slice(0, 10) },
  })
  await page.goto(`${base}/results?value=${(await added.json()).id}`)
  const tab = page.getByRole('link', { name: /^Data check/ })
  await tab.click()
  const question = page.getByText('Potassium has an unusual printed range')
  let checks = 0
  page.on('response', (answer) => { if (answer.url().includes('/check?')) checks += 1 })
  await expect(question).toBeVisible()
  await page.goBack()
  const before = checks
  await page.getByLabel('Range as printed').fill('3.5 - 5.1')
  await page.getByRole('button', { name: 'Save correction' }).click()
  await expect.poll(() => checks).toBeGreaterThan(before)
  await tab.click()
  await expect(page.getByRole('heading', { name: 'Recent changes' })).toBeVisible()
  await expect(question).toBeHidden()
})

demo('a marker that was added by hand can be chosen again', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.request.post(`/api/people/${base.split('/')[2]}/results`, {
    headers: { 'x-blutbild-buddy': '1' },
    data: { marker_id: null, name: 'Invented factor', value: '12', unit: 'U/l', range: '', date: '2026-01-05' },
  })
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: 'Review now' }).click()
  // It takes its unit along, but not if there is one on the page.
  const marker = page.getByLabel('Marker', { exact: true })
  await marker.selectOption({ label: 'Invented factor' })
  await expect(page.getByLabel('Name of the marker')).toHaveValue('Invented factor')
  await expect(page.getByLabel('Unit', { exact: true })).toHaveValue('mmol/l')
  await marker.selectOption({ label: 'Another marker' })
  await expect(page.getByLabel('Name of the marker')).toHaveValue('')
  await page.getByRole('button', { name: 'Add a missing value' }).click()
  await marker.selectOption({ label: 'Invented factor' })
  await expect(page.getByLabel('Unit', { exact: true })).toHaveValue('U/l')
  await page.getByLabel('Value', { exact: true }).fill('14')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(page.getByRole('button', { name: /^Invented factor/ })).toBeVisible()
})

demo('if two readings differ, the review shows both', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const report = await page.evaluate(async (path) => {
    const list = await fetch(`/api${path}/reports`).then((one) => one.json())
    return (list.reports ?? list).find((one: { state: string }) => one.state === 'review').id
  }, base.replace('/p/', '/people/'))
  // The question about potassium, as each kind of second reading leaves it.
  let entry: object = {}
  const answer = async (route: Route) => {
    const response = await route.fetch()
    const body = await response.json()
    const item = body.items.find((one: { printed: { name?: string } }) => one.printed.name === 'Kalium')
    item.printed = { ...item.printed, value: '4,9' }
    item.content = { ...item.content, value: '4,9' }
    Object.assign(item, { decision: null }, entry)
    await route.fulfill({ response, json: body })
  }
  const show = async (now: object, on = page) => {
    entry = now
    await on.goto(`${base}/reports/${report}`)
    await on.getByRole('button', { name: /^Kalium|^Potassium/ }).first().click()
  }
  const ai = { state: 'unsure', why: 'differs', value: '4,1', unit: 'mmol/l', range: '3,5 - 5,1' }
  const twice = { code: 'readings_differ', other: ['4,8', 'mmol/l', '3,5 - 5,1'] }
  await page.route(`**/reports/${report}?*`, answer)

  await show({ questions: [{ code: 'hard_to_read' }], ai })
  await expect(page.getByText('It read something else than the first time.')).toBeVisible()
  await expect(page.locator('dl', { hasText: 'AI review' }).locator('dt')).toHaveText(['First reading', 'AI review'])
  await expect(page.locator('dl', { hasText: 'AI review' }).locator('dd')).toHaveText(['4,9 mmol/l (3,5 - 5,1)', '4,1 mmol/l (3,5 - 5,1)'])
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/both-readings.png`, fullPage: true })

  await show({ questions: [twice], ai })
  await expect(page.getByText('First time: 4,9 mmol/l (3,5 - 5,1). Second time: 4,8 mmol/l (3,5 - 5,1).')).toBeVisible()
  await expect(page.locator('dl', { hasText: 'AI review' }).locator('dt')).toHaveText(['First reading', 'Second reading', 'AI review'])

  await show({ questions: [{ code: 'hard_to_read' }], ai: { ...ai, value: '', unit: '', range: '' } })
  await expect(page.locator('dl', { hasText: 'AI review' }).locator('dd')).toHaveText(['4,9 mmol/l (3,5 - 5,1)', 'nothing'])

  await show({ questions: [{ code: 'differs_from_saved', saved: { value: '4,6', unit: 'mmol/l', range: '3,5 - 5,1' } }] })
  await expect(page.getByText('Saved so far: 4,6 mmol/l (3,5 - 5,1). Read now: 4,9 mmol/l (3,5 - 5,1).')).toBeVisible()

  const phone = await open({ ...devices['iPhone SE'], locale: 'de-DE', colorScheme: 'light' })
  await signIn(phone)
  await phone.route(`**/reports/${report}?*`, answer)
  await show({ questions: [twice], ai }, phone)
  await expect(phone.getByText('Erstes Einlesen')).toBeVisible()
  await checkPage(phone)
  if (SHOTS) await phone.screenshot({ path: `${SHOTS}/both-readings-phone.png`, fullPage: true })
})

demo('on a phone, the review goes on where the next question starts', async ({ open }) => {
  const { defaultBrowserType: _, ...phone } = devices['iPhone 13']
  const page = await open(phone)
  const base = await signIn(page)
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: 'Review now' }).click()
  await page.getByRole('button', { name: 'Use the suggestion' }).click()
  await expect(page.getByText('Question 2 of 2')).toBeInViewport()
  await expect(page.getByRole('heading', { level: 2, name: /^Beurteilung/ })).toBeInViewport()
  await page.getByRole('button', { name: 'Don’t import' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Ready to import' })).toBeInViewport()
  await expect(page.getByRole('button', { name: /^Import 6/ })).toBeInViewport({ ratio: 1 })
  // An entry of the list below opens at its start as well.
  await page.getByRole('button', { name: /^Uric acid/ }).click()
  await expect(page.getByRole('heading', { level: 2, name: 'Uric acid' })).toBeInViewport()

  // All parts of the results can be seen, also the last one.
  await page.goto(`${base}/results`)
  await expect(page.getByRole('link', { name: /^Data check/ })).toBeInViewport({ ratio: 1 })
})

demo('no risks is only said if there was something to look at', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/risks`)
  await page.getByRole('main').getByRole('link', { name: /High blood pressure and high LDL/ }).click()
  // Only one of the two has no limit.
  await expect(page.getByText('For LDL cholesterol, this app has no checked limit')).toBeVisible()
  await page.goto(`${await pagesOf(page, 'Robin Sample')}/risks`)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('No results to check yet')
  await expect(page.getByText('No open risks')).toHaveCount(0)
})

demo('a long status does not squeeze the name of a marker', async ({ open }) => {
  const page = await open({ locale: 'de-DE' })
  const base = await signIn(page)
  const added = await page.request.post(`/api/people/${base.split('/')[2]}/results`, {
    headers: { 'x-blutbild-buddy': '1' },
    data: { marker_id: 'esr', name: 'BSG', value: '1', unit: 'mm/h', range: '3 - 20', date: '2026-12-05' },
  })
  expect(added.ok()).toBe(true)
  for (const width of [1360, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 900 })
    await page.goto(`${base}/trends`)
    await expect(page.getByText('es zählen aber nur hohe Werte').first()).toBeVisible()
    await checkPage(page)
    if (SHOTS) await page.getByRole('main').getByRole('link', { name: /BSG/ }).screenshot({ path: `${SHOTS}/status-${width}.png` })
  }
})

demo('a range may be below zero', async ({ open }) => {
  const page = await open()
  await signIn(page)
  await page.goto('/settings/knowledge/markers/base_excess')
  const low = page.getByLabel('From', { exact: true }).first()
  await expect(low).toHaveValue('-3')
  await expect(page.locator('[aria-invalid=true]')).toHaveCount(0)
  await low.fill('−2.5')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await page.reload()
  await expect(low).toHaveValue('-2.5')
})

for (const [name, options] of [
  ['desktop, English, dark', { viewport: { width: 1280, height: 900 } }],
  ['desktop, German, light', { viewport: { width: 1000, height: 800 }, locale: 'de-DE', colorScheme: 'light' }],
  ['phone, German, dark', { ...devices['iPhone SE'], locale: 'de-DE' }],
] as const) {
  demo(`pages with results are accessible and fit: ${name}`, async ({ open }) => {
    demo.setTimeout(180_000)
    const { defaultBrowserType: _, ...rest } = { defaultBrowserType: '', ...options }
    const page = await open(rest)
    const base = await signIn(page)
    const [review, done] = await page.evaluate(async (path) => {
      const list = await fetch(`/api${path}/reports`).then((one) => one.json())
      return ['review', 'done'].map((state) => list.find((one: { state: string }) => one.state === state).id)
    }, base.replace('/p/', '/people/'))
    const robin = await pagesOf(page, 'Robin Sample')
    const foreign = await page.evaluate(
      (path) => fetch(`/api${path}/reports`).then((one) => one.json()).then((list) => list[0].id),
      robin.replace('/p/', '/people/'))
    await page.goto(`${base}/risks/holistic`)
    await page.getByRole('button', { name: /^(Start the analysis|Analyse starten)/ }).click()
    await expect(page.getByRole('heading', { level: 3 })).toHaveCount(3)
    // The first risk, opened.
    await page.goto(`${base}/risks`)
    const risk = await page.getByRole('main').getByRole('link', { name: /LDL/ }).first().getAttribute('href')
    for (const place of [
      'overview', 'overview?area=lipids', 'overview?area=kidneys', 'risks', risk!, 'risks/holistic', 'results',
      'results?add=1', 'trends', 'trends/marker/ldl_cholesterol', 'trends/pressure',
      'trends/glucose', 'results/pressure', 'results/glucose', 'overview?area=heart', 'doctor', 'results/findings',
      'results/findings/new', 'results/check', 'reports', `reports/${review}`, `reports/${done}`,
      `${robin}/reports/${foreign}`,
      'assistant', '/settings/model', '/settings/knowledge', '/settings/knowledge/markers/potassium',
      '/settings/knowledge/rules/trend_reports', '/settings/tasks',
    ]) {
      await page.goto(/^\/(p|settings)\//.test(place) ? place : `${base}/${place}`)
      await expect(page.getByRole('heading', { level: 1 }).first()).toBeAttached()
      await page.waitForLoadState('networkidle')
      await checkPage(page)
      if (SHOTS)
        await page.screenshot({ path: `${SHOTS}/${name.split(',')[0]}-${place.replace(/\W/g, '-')}.png`, fullPage: true })
    }
  })
}

demo('a value that the doctor has explained', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const add = (value: string, ago: number, note = '') => page.evaluate(async ([path, text, days, note]) => {
    const date = new Date(Date.now() - Number(days) * 864e5).toLocaleDateString('sv')
    const answer = await fetch(`/api${path}/results`.replace('/p/', '/people/'), {
      method: 'POST', headers: { 'X-Blutbild-Buddy': '1', 'Content-Type': 'application/json' },
      body: JSON.stringify({ marker_id: 'ck', value: text, unit: 'U/l', range: '< 190', date, note, confirmed: true }),
    })
    if (!answer.ok) throw new Error(await answer.text())
  }, [base, value, ago, note] as const)
  await add('1240', 9, 'Sore muscles that week')
  await page.goto(`${base}/risks`)
  await page.getByRole('link', { name: /^Creatine kinase \(CK\) above the range/ }).click()
  await expect(page.getByText('Contact your doctor today.')).toBeVisible()
  await page.getByRole('button', { name: 'Mark as discussed' }).click()
  await page.getByLabel('Note').fill('Weight training the day before, troponin normal')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Contact your doctor today.')).toBeVisible()
  await expect(page.getByText('Note: Sore muscles that week')).toBeVisible()

  // The report for the doctor has what was discussed. Own notes are only in it if ticked.
  await page.goto(`${base}/doctor`)
  const paper = page.getByRole('article', { name: 'Preview of the report' })
  await expect(paper).toContainText('Weight training the day before, troponin normal')
  await expect(paper).not.toContainText('Sore muscles')
  await expect(page.getByLabel('Your notes on values and findings')).not.toBeChecked()
  await page.getByLabel('Your notes on values and findings').check()
  await expect(paper).toContainText('Note of the patient: Sore muscles that week')
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/doctor-notes.png`, fullPage: true })
  await page.goto(`${base}/risks/outside:ck`)

  // The note need not be typed again. For such a value a doctor must really know it.
  await page.getByRole('button', { name: 'Mark as clarified' }).click()
  await expect(page.getByLabel('What the doctor said')).toHaveValue('Weight training the day before, troponin normal')
  await expect(page.getByRole('button', { name: 'Save' })).toBeDisabled()
  await page.getByLabel(/^A doctor has seen exactly this value/).check()
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/clarify-dialog.png` })
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('dialog')).toBeHidden()
  await expect(page.getByText('Contact your doctor today.')).toBeHidden()
  await expect(page.getByText(/^Clarified on .* Noted by Admin/)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Clarified', exact: true })).toBeVisible()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/clarified-risk.png`, fullPage: true })

  await page.goto(`${base}/overview?area=heart`)
  await expect(page.getByText('Outside the range, but clarified with a doctor: Creatine kinase (CK).')).toBeVisible()
  await expect(page.getByText('Clearly above range, clarified').first()).toBeVisible()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/clarified-overview.png`, fullPage: true })
  await page.goto(`${base}/doctor`)
  const sheet = page.getByRole('article', { name: 'Preview of the report' })
  await expect(sheet).toContainText('Already clarified with a doctor')
  await expect(sheet).toContainText('troponin normal')
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/clarified-doctor.png`, fullPage: true })

  // A new unusual value brings the alert back, with the earlier note beside it.
  await add('410', 1)
  await page.goto(`${base}/risks/outside:ck`)
  await expect(page.getByText(/^An earlier value \(Creatine kinase \(CK\) 1,?240 U\/l, .*troponin normal$/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Mark as clarified' })).toBeVisible()
  await expect(page.getByText('Not noted yet.')).toBeVisible()
  await page.getByRole('button', { name: 'Mark as clarified' }).click()
  await expect(page.getByLabel('What the doctor said')).toHaveValue('')
  await page.getByRole('button', { name: 'Cancel' }).click()
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/clarified-back.png`, fullPage: true })
})

demo('a change by somebody else is not overwritten', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/results/findings/new`)
  await page.getByLabel('Short description').fill('Shared finding')
  await page.getByLabel('Area').selectOption({ label: 'Digestion' })
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('heading', { name: 'Shared finding' })).toBeVisible()
  await expect(page).not.toHaveURL(/new$/)
  const other = await page.context().newPage()
  await other.goto(page.url())
  await expect(other.getByLabel('Note')).toBeVisible()
  // The same person can save several times in a row.
  for (const note of ['First note', 'Second note ']) {
    await page.getByLabel('Note').fill(note)
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  }
  await other.getByLabel('Note').fill('Too late')
  await other.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(other.getByRole('alert')).toContainText('Someone else has changed this')
  await other.reload()
  await expect(other.getByLabel('Note')).toHaveValue('Second note')

  await page.goto(`${base}/results`)
  await page.getByRole('button', { name: /^LDL cholesterol,/ }).last().click()
  await page.getByText('Personal target for this marker').click()
  await page.getByLabel('Range', { exact: true }).fill('< 160')
  for (const note of ['First reason', 'Second reason']) {
    await page.getByLabel('Note').last().fill(note)
    const answer = page.waitForResponse((one) => one.request().method() === 'PUT')
    await page.getByRole('button', { name: 'Save target' }).click()
    expect((await answer).status()).toBe(200)
    await expect(page.getByRole('button', { name: 'Save target' })).toBeEnabled()
    await expect(page.getByLabel('Note').last()).toHaveValue(note)
  }
})

demo('a long conversation says what the assistant no longer knows', async ({ open }) => {
  const page = await open({ viewport: { width: 360, height: 740 } })
  const base = await signIn(page)
  const path = `/api/people/${base.split('/')[2]}/conversations`
  const headers = { 'x-blutbild-buddy': '1' }
  let chat = path
  for (let number = 1; number <= 7; number++) {
    const text = `Question ${number}. ${'I often have a headache after work. '.repeat(50)}`
    const answer = await page.request.post(chat, { headers, data: { text, language: 'en' } })
    expect(answer.ok()).toBe(true)
    if (chat === path) chat = `${path}/${(await answer.json()).id}`
    await expect.poll(async () => (await (await page.request.get(chat)).json()).messages.at(-1).state).toBe('done')
  }
  await page.goto(`${base}/assistant/${chat.split('/').at(-1)}`)
  await expect(page.getByText(/^This conversation has become long\. The assistant no longer knows your first \d messages and its first \d answers\./)).toBeVisible()
  await checkPage(page)
})

demo('a value from the wrong row of a PDF', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  // The pretend model always reads 23 and 17 in these two rows. In this PDF it is the other way round.
  const pdf = execFileSync('../.venv/bin/python', ['-c', [
    'import sys', 'from blutbild_buddy import samples', 'page = samples.pdf(samples.BLOOD)',
    'page = page.replace(b"(23) Tj", b"(xx) Tj").replace(b"(17) Tj", b"(23) Tj").replace(b"(xx) Tj", b"(17) Tj")',
    'sys.stdout.buffer.write(page)'].join('\n')])
  await uploadReport(page, { name: 'rows.pdf', mimeType: 'application/pdf', buffer: pdf })
  await page.goto(`${base}/reports`)
  await page.getByRole('link', { name: /^Review.*2 May 2024/ }).click()
  await page.getByRole('button', { name: 'Yes, it belongs to Alex Sample' }).click()
  await expect(page.getByText('The text of the PDF has 17 in this row.')).toBeVisible()
  await checkPage(page)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/row-computer.png` })
  const phone = await open({ viewport: { width: 390, height: 844 }, locale: 'de-DE', deviceScaleFactor: 2 })
  await signIn(phone)
  await phone.goto(new URL(page.url()).pathname)
  await expect(phone.getByText('Im Text des PDFs steht in dieser Zeile 17.')).toBeVisible()
  await checkPage(phone)
  if (SHOTS) await phone.screenshot({ path: `${SHOTS}/row-phone.png` })
  await page.getByRole('button', { name: 'Use the suggestion: 17 U/l' }).click()
  await expect(page.getByText('The text of the PDF has 23 in this row.')).toBeVisible()
})
