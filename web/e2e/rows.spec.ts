import { devices, expect, type Page } from '@playwright/test'
import { demo, signIn } from './server'

/** The chosen rows of the page, with whatever would cut off the bar at their left edge. */
const chosen = (page: Page) => page.locator('main .chosen-row').filter({ visible: true }).evaluateAll((rows) => rows.map((row) => {
  const bar = getComputedStyle(row, '::before')
  const left = row.getBoundingClientRect().left + parseFloat(bar.left)
  const cut = []
  for (let one = row.parentElement; one; one = one.parentElement)
    if (getComputedStyle(one).overflowX !== 'visible' && one.getBoundingClientRect().left > left) cut.push(one.className)
  return {
    marked: ['aria-current', 'aria-pressed'].some((name) => !['false', null].includes(row.getAttribute(name))),
    width: bar.width, inside: left >= 0, cut,
  }
}))
const add = async (page: Page, base: string, what: string, data: object) => {
  const answer = await page.request.post(`/api/people/${base.split('/')[2]}/${what}`, { headers: { 'x-blutbild-buddy': '1' }, data })
  expect(answer.ok()).toBe(true)
  return answer.json()
}
const glucose = { day: new Date().toISOString().slice(0, 10), time: '07:30', context: 'fasting', value: '99', unit: 'mg/dl' }
const BAR = { marked: true, width: '4px', inside: true, cut: [] }

demo('the chosen row of every list has a bar that nothing cuts off', async ({ open }) => {
  const page = await open({ viewport: { width: 1360, height: 900 } })
  const base = await signIn(page)
  await add(page, base, 'glucose', glucose)
  const { id } = await add(page, base, 'conversations', { text: 'Is my LDL too high?', language: 'en', areas: [], about: null })
  // On the overview, the area and the marker inside it.
  for (const [path, count] of [['overview', 2], ['trends', 1], ['trends/glucose', 1], ['risks', 1], ['results/findings', 1], [`assistant/${id}`, 1]] as const) {
    await page.goto(`${base}/${path}`)
    await expect.poll(() => chosen(page), path).toEqual(Array(count).fill(BAR))
  }
  await page.goto(`${base}/overview`)
  await page.getByRole('link', { name: '1 report to review' }).click()
  await expect(page).toHaveURL(/\/reports\/\w+$/)
  await expect.poll(() => chosen(page)).toEqual([BAR])
  // The menu of the settings is such a list too.
  for (const path of ['account', 'knowledge/markers/potassium']) {
    await page.goto(`/settings/${path}`)
    await expect.poll(() => chosen(page), path).toEqual([BAR])
  }
})

demo('the menu of the settings stays in view, and the list of licences is folded', async ({ open }) => {
  // Lower than the menu, so that the menu has to scroll by itself.
  const page = await open({ viewport: { width: 1280, height: 420 } })
  await signIn(page)
  await page.goto('/settings/knowledge')
  await expect(page.getByRole('heading', { name: /^Markers/ })).toBeVisible()
  await page.mouse.move(900, 300)
  await page.mouse.wheel(0, 5000)
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(3000)
  const menu = page.getByRole('navigation', { name: 'Settings' })
  await expect(menu.getByRole('link', { name: 'Account' })).toBeInViewport()
  await menu.getByRole('link', { name: 'Activity' }).scrollIntoViewIfNeeded()
  await expect(menu.getByRole('link', { name: 'Activity' })).toBeInViewport()
  expect(await page.evaluate(() => scrollY)).toBeGreaterThan(3000)
  await page.goto('/settings/about')
  const all = page.getByText(/^Show all \d+ parts$/)
  const part = page.getByText(/^react-dom /)
  await expect(all).toBeVisible()
  await expect(part).toBeHidden()
  await all.click()
  await expect(part).toBeVisible()
})

demo('on a phone the bar fits beside the list, and only a chosen row has one', async ({ open }) => {
  const { defaultBrowserType: _, ...phone } = devices['iPhone SE']
  const page = await open(phone)
  const base = await signIn(page)
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  expect(await chosen(page)).toEqual([])
  await add(page, base, 'glucose', glucose)
  await page.goto(`${base}/trends/glucose`)
  await expect.poll(() => chosen(page)).toEqual([BAR])
})
