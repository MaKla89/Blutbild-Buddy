import { expect, type Page } from '@playwright/test'
import { checkPage, demo, setUp, signIn, addPerson, pagesOf, test } from './server'

const LIST = `<body style="margin:0;padding:44px 50px;width:620px;background:#fdfcf4;color:#1b2f6b;font:34px/1.9 cursive">
  <b>Blutdruck</b><br>5.3.&ensp;7:30&ensp;128/82&ensp;P 64<br>5.3.&ensp;19:10&ensp;134/86&ensp;P 70<br>
  6.3.&ensp;7:25&ensp;131/84&ensp;P 66<br>6.3.&ensp;19:05&ensp;137/88&ensp;P 71<br>7.3.&ensp;7:40&ensp;126/81&ensp;P 63</body>`

/** An invented handwritten list. */
async function photo(page: Page) {
  const paper = await page.context().newPage()
  await paper.setViewportSize({ width: 720, height: 560 })
  await paper.setContent(LIST)
  const buffer = await paper.screenshot({ type: 'jpeg' })
  await paper.close()
  return { name: 'list.jpg', mimeType: 'image/jpeg', buffer }
}

demo('the language model copies a photo, and a person checks every reading', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.goto(`${base}/results/pressure`)
  await page.getByTestId('readings').setInputFiles(await photo(page))
  await expect(page.getByText('The app cannot read a photo by itself')).toBeVisible()
  await page.getByRole('button', { name: 'Let the language model read it' }).click()
  await expect(page.getByRole('img', { name: 'The picture with your readings' })).toBeVisible({ timeout: 30_000 })

  // One number was read differently the second time, so this row waits for a decision.
  await expect(page.getByText('1 reading is uncertain. 1 is not ticked.', { exact: false })).toBeVisible()
  const row = page.getByRole('listitem').filter({ hasText: '137/88' })
  await expect(row).toContainText('Read differently the second time: 6.3., 19:05, 131/88')
  await expect(row.getByRole('checkbox')).not.toBeChecked()

  // Without a year, nothing can be saved.
  await expect(page.getByRole('button', { name: 'Nothing new to save' })).toBeDisabled()
  await page.getByLabel('Which year are the dates from?').fill('2020')
  await expect(page.getByRole('button', { name: 'Save 4 readings' })).toBeEnabled()
  await row.getByRole('checkbox').click()
  await expect(page.getByRole('button', { name: 'Save 5 readings' })).toBeEnabled()
  await checkPage(page)

  // What is not possible is named beside the row and left out.
  await page.getByRole('button', { name: /^Correct: 7\.3\.2020/ }).click()
  await page.getByLabel('Upper value').fill('70')
  await page.getByRole('button', { name: 'Apply' }).click()
  await expect(page.getByText('Not saved: These values are not possible.')).toBeVisible()
  await page.getByRole('button', { name: /^Correct: 7\.3\.2020/ }).click()
  await page.getByLabel('Upper value').fill('127')
  await page.getByRole('button', { name: 'Apply' }).click()

  // Nothing is lost if somebody looks at another page.
  await page.goto(`${base}/overview`)
  await page.goto(`${base}/results/pressure`)
  await expect(page.getByText('The language model has copied 5 readings. They are not saved yet.')).toBeVisible()
  await checkPage(page)
  await page.getByRole('button', { name: 'Check them now' }).click()
  await page.getByLabel('Which year are the dates from?').fill('2020')
  await page.getByRole('button', { name: 'Save 4 readings' }).click()
  await expect(page.getByText('4 readings saved.')).toBeVisible()
  await expect(page.getByText('They are not saved yet.')).toHaveCount(0)
  await expect(page.getByText('list.jpg').first()).toBeVisible()
})

demo('a photo of a diary that was uploaded as a report goes to its import', async ({ open }) => {
  const page = await open()
  const base = await signIn(page)
  await page.getByTestId('upload').setInputFiles(await photo(page))
  const title = page.getByRole('heading', { name: '“list.jpg” seems to hold readings from home' })
  await expect(title).toBeVisible({ timeout: 30_000 })
  await checkPage(page)
  await page.goto(`${base}/overview`)
  await page.getByRole('link', { name: '1 file with readings from home is waiting' }).click()
  await page.getByRole('link', { name: 'Open: list.jpg' }).click()
  await expect(page.getByRole('heading', { name: 'This file seems to hold readings from home' })).toBeVisible()
  await checkPage(page)

  // The import gets the file, and the report stays until the readings are saved.
  await page.getByRole('button', { name: 'Open the import with this file' }).click()
  await expect(page).toHaveURL(/\/results\/pressure$/)
  await page.getByRole('button', { name: 'Let the language model read it' }).click()
  await expect(page.getByRole('img', { name: 'The picture with your readings' })).toBeVisible({ timeout: 30_000 })
  // Also if somebody looks at another page in the meantime.
  await page.goto(`${base}/reports`)
  await expect(title).toBeVisible()
  await page.goto(`${base}/results/pressure`)
  await page.getByRole('button', { name: 'Check them now' }).click()
  await page.getByLabel('Which year are the dates from?').fill('2020')
  await page.getByRole('button', { name: 'Save 4 readings' }).click()
  await expect(page.getByText('4 readings saved.')).toBeVisible()
  await page.getByRole('link', { name: 'Reports', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Reports', exact: true })).toBeVisible()
  await expect(page.getByText('list.jpg')).toHaveCount(0)
})

demo('a person can still let it be read as a report, on a phone', async ({ open }) => {
  const page = await open({ viewport: { width: 390, height: 844 } })
  await signIn(page)
  await page.getByTestId('upload').setInputFiles(await photo(page))
  await expect(page.getByRole('heading', { name: 'seems to hold readings from home' })).toBeVisible({ timeout: 30_000 })
  await checkPage(page)
  await page.getByRole('button', { name: 'Read it as a report anyway' }).click()
  await expect(page.getByRole('heading', { name: 'seems to hold readings from home' })).toHaveCount(0)
  await expect(page.getByRole('heading', { name: /ready to review/ })).toBeVisible({ timeout: 30_000 })
})

demo('a table with one column per day, on a phone', async ({ open }) => {
  const page = await open({ viewport: { width: 390, height: 844 } })
  const base = await signIn(page)
  await page.goto(`${base}/results/weight`)
  await page.getByTestId('weight').setInputFiles({
    name: 'scale.csv', mimeType: 'text/csv',
    buffer: Buffer.from('Tag;01.03.2020;02.03.2020;03.03.2020\nGewicht;82,4;82,1;81,9\nSchritte;8000;7500;9100\n'),
  })
  await page.getByRole('button', { name: 'Let the language model read it' }).click({ timeout: 30_000 })
  await expect(page.getByText('Row 2: Gewicht;82,4;82,1;81,9').first()).toBeVisible({ timeout: 30_000 })
  await expect(page.getByText('1 line with numbers has no reading')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Save 3 readings' })).toBeEnabled()
  await checkPage(page)
  for (const box of await page.getByRole('listitem').filter({ hasText: '2020' }).getByRole('checkbox').all()) {
    await box.click()
    await expect(box).toBeEnabled()
  }
  await expect(page.getByText('No reading would be saved yet.', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: 'Discard' }).click()
  await expect(page.getByText('Row 2: Gewicht')).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Weight at home' })).toBeVisible()
  await expect(page.getByText('not saved yet')).toHaveCount(0)
})

test('without a language model, a photo only gets an explanation', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  await page.goto(`${await pagesOf(page, 'Alex Sample')}/results/glucose`)
  await page.getByTestId('glucose').setInputFiles(await photo(page))
  await expect(page.getByText('None is connected yet.', { exact: false })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Let the language model read it' })).toHaveCount(0)
  await checkPage(page)
})
