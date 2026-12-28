import { expect, type Page } from '@playwright/test'
import { checkPage, demo, signIn } from './server'

const ask = async (page: Page, question: string) => {
  await page.getByRole('textbox', { name: 'Your question' }).fill(question)
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
}
/** The newest vitamin D of Alex Sample, as the server has it. */
const vitamin = async (page: Page, base: string) => {
  const all = await (await page.request.get(`/api/people/${base.split('/')[2]}/results`)).json()
  return all.results.filter((one: { marker_id: string }) => one.marker_id === 'vitamin_d').at(-1)
}

demo('a value from the chat: not used any more, undone, then corrected', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/assistant`)
  await ask(page, 'My doctor says the vitamin D was a measurement error.')
  const card = page.getByRole('group', { name: 'Stop using this' })
  await expect(card).toContainText('Vitamin D (25-OH) 9 µg/l')
  await expect(card).toContainText('My doctor says the vitamin D was a measurement error')
  expect((await vitamin(page, base)).used).toBe(true)
  await checkPage(page)
  await card.getByRole('button', { name: 'Apply' }).click()
  await expect(card).toContainText('applied')
  expect((await vitamin(page, base)).used).toBe(false)
  await card.getByRole('link', { name: /^View or undo/ }).click()
  await page.getByRole('button', { name: /^Undo/ }).first().click()
  await expect.poll(async () => (await vitamin(page, base)).used).toBe(true)

  await page.goto(`${base}/assistant`)
  await ask(page, 'The vitamin D has a typing error, it is 29')
  const correct = page.getByRole('group', { name: 'Correct the value' })
  await expect(correct).toContainText('9 → 29 µg/l')
  await correct.getByRole('button', { name: 'Apply' }).click()
  await expect(correct).toContainText('applied')
  const now = await vitamin(page, base)
  expect([now.value, now.unit, now.corrected]).toEqual([29, 'µg/l', true])
})

demo('several values are ticked one by one, and nothing happens after cancel', async ({ open }) => {
  const page = await open({ viewport: { width: 360, height: 740 } })
  const base = await signIn(page)
  await page.goto(`${base}/assistant`)
  await ask(page, 'My blood values are fine, says my doctor.')
  const card = page.getByRole('group', { name: 'Mark as clarified with a doctor' })
  await expect(card.getByRole('listitem').first()).toBeVisible()
  await checkPage(page)
  await card.getByRole('button', { name: 'Check and apply' }).click()
  const dialog = page.getByRole('dialog')
  const boxes = dialog.getByRole('checkbox')
  expect(await boxes.count()).toBeGreaterThan(1)
  for (const one of await boxes.all()) await expect(one).not.toBeChecked()
  await expect(dialog.getByRole('button', { name: 'Save' })).toBeDisabled()
  await expect(dialog.getByLabel(/^What the doctor said|explanation/i)).toHaveValue('My blood values are fine, says my doctor')
  await dialog.getByRole('checkbox', { name: /^LDL/ }).check()
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(card).toContainText('applied')
  const all = await (await page.request.get(`/api/people/${base.split('/')[2]}/results`)).json()
  expect(all.results.filter((one: { clarified: object | null }) => one.clarified).map((one: { marker_id: string }) => one.marker_id)).toEqual(['ldl_cholesterol'])

  await ask(page, 'I talked to my doctor about it.')
  const talked = page.getByRole('group', { name: 'Mark as discussed' })
  await talked.getByRole('button', { name: 'Cancel' }).click()
  await expect(talked).toContainText('not applied')
  await ask(page, 'I talked to my doctor about it.')
  await page.getByRole('button', { name: 'Check and apply' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click()
  await expect(talked.last()).toContainText('Mark as discussed: applied')
})

demo('every value below an answer can be edited', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/assistant`)
  await ask(page, 'What should I ask?')
  await page.getByRole('link', { name: /^Edit value: LDL cholesterol/ }).click()
  await expect(page.getByRole('button', { name: 'Save correction' })).toBeVisible()
})

demo('a value behind a warning needs one more tick', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  const day = new Date().toLocaleDateString('sv')
  expect((await page.request.post(`/api/people/${base.split('/')[2]}/results`, {
    headers: { 'x-blutbild-buddy': '1' },
    data: { marker_id: 'potassium', value: '6.8', unit: 'mmol/l', range: '3.5-5.1', date: day, confirmed: true },
  })).ok()).toBe(true)
  await page.goto(`${base}/assistant`)
  await ask(page, 'The Potassium was a measurement error.')
  const card = page.getByRole('group', { name: 'Stop using this' })
  await expect(card).toContainText('the warning goes away')
  await expect(card.getByRole('button', { name: 'Apply' })).toBeDisabled()
  await card.getByRole('checkbox').check()
  await card.getByRole('button', { name: 'Apply' }).click()
  await expect(card).toContainText('applied')
})
