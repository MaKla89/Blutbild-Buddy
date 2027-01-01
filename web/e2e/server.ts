import { type ChildProcess, spawn } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { AxeBuilder } from '@axe-core/playwright'
import { type Browser, type BrowserContextOptions, expect, type Page, test as base } from '@playwright/test'

export const PASSWORD = 'invented password one'

const freePort = () =>
  new Promise<number>((done) => {
    const probe = createServer().listen(0, '127.0.0.1', () => {
      const { port } = probe.address() as { port: number }
      probe.close(() => done(port))
    })
  })

/** Waits until the app answers. If it does not, the error names what the app printed. */
async function started(process: ChildProcess, seconds: number, find: (output: string) => string | undefined) {
  let output = ''
  process.stdout!.on('data', (part) => (output += part))
  process.stderr!.on('data', (part) => (output += part))
  const end = Date.now() + seconds * 1000
  while (Date.now() < end && process.exitCode === null) {
    const url = find(output)
    if (url && await fetch(`${url}/api/health`).then((one) => one.ok, () => false)) return { url, output }
    await new Promise((done) => setTimeout(done, 100))
  }
  const state = process.exitCode === null ? `is not ready after ${seconds} seconds` : `ended with ${process.exitCode}`
  process.kill('SIGKILL')
  throw new Error(`The app ${state}. It printed:\n${output}`)
}

type Server = { url: string; code: string }

export const test = base.extend<{ server: Server; open: (options?: BrowserContextOptions) => Promise<Page> }>({
  server: async ({}, use) => {
    const data = mkdtempSync(join(tmpdir(), 'blutbild-e2e-'))
    const port = await freePort()
    const process = spawn('../.venv/bin/blutbild-buddy', ['--data', data, 'serve', '--port', `${port}`])
    const { url, output } = await started(process, 20, () => `http://127.0.0.1:${port}`)
    const code = output.match(/\b\w{4}-\w{4}-\w{4}\b/)?.[0] ?? ''
    await use({ url, code })
    process.kill()
    rmSync(data, { recursive: true, force: true })
  },
  // Another browser of another person. Fails if the page reports an error.
  open: async ({ browser, server }, use) => {
    const problems: string[] = []
    const pages: Page[] = []
    await use(async (options = {}) => {
      const page = await newPage(browser, server.url, options, problems)
      pages.push(page)
      return page
    })
    for (const page of pages) {
      // A request that a test still passes on when it ends is no mistake.
      await page.unrouteAll({ behavior: 'ignoreErrors' })
      await page.context().unrouteAll({ behavior: 'ignoreErrors' })
      await page.context().close()
    }
    expect(problems).toEqual([])
  },
})

/** The app with invented results and a pretend language model, see tests/demo.py. */
export const demo = test.extend({
  server: async ({}, use) => {
    // It takes a while to fill. So it chooses its port itself and keeps it from the beginning.
    const process = spawn('../.venv/bin/python', ['../tests/demo.py', '--port', '0'])
    const { url } = await started(process, 50, (output) => output.match(/http:\/\/127\.0\.0\.1:\d+/)?.[0])
    await use({ url, code: '' })
    process.kill('SIGINT')
  },
})

async function newPage(
  browser: Browser, url: string, options: BrowserContextOptions, problems: string[],
) {
  const context = await browser.newContext({ baseURL: url, ...options })
  const page = await context.newPage()
  page.on('pageerror', (error) => problems.push(String(error)))
  page.on('console', (message) => {
    // The browser also reports refused requests. The tests check those themselves.
    if (message.type() === 'error' && !message.text().startsWith('Failed to load resource'))
      problems.push(message.text())
  })
  return page
}

/** Returns the address of the person that opens first, Alex Sample. */
export async function signIn(page: Page) {
  await page.goto('/')
  await page.getByLabel('Name').fill('Admin')
  await page.getByLabel(/^(Password|Passwort)/).fill(PASSWORD)
  await page.getByRole('button', { name: /^(Sign in|Anmelden)$/ }).click()
  await page.waitForURL(/\/overview$/)
  return new URL(page.url()).pathname.replace(/\/overview$/, '')
}

/** The address of another person's pages. */
export async function pagesOf(page: Page, name: string) {
  const id = await page.evaluate(async (wanted) => {
    const people = await fetch('/api/people').then((one) => one.json())
    return people.find((one: { name: string }) => one.name === wanted).id
  }, name)
  return `/p/${id}`
}

export async function setUp(page: Page, code: string, name = 'Admin') {
  await page.goto('/')
  await page.getByLabel(/^(Setup code|Einrichtungscode)/).fill(code)
  await page.getByLabel('Name').fill(name)
  await page.getByLabel(/^(New password|Neues Passwort)/).fill(PASSWORD)
  await page.getByLabel(/^(Repeat password|Passwort wiederholen)/).fill(PASSWORD)
  await page.getByRole('button', { name: /Create account|Konto anlegen/ }).click()
  await expect(page.getByRole('heading', { level: 1, name: /Whose results|Wessen/ })).toBeVisible()
}

export async function addPerson(page: Page, name: string) {
  await page.goto('/welcome')
  await page.getByRole('textbox', { name: 'Name' }).fill(name)
  await page.getByLabel(/Date of birth|Geburtsdatum/).fill('1974-05-06')
  await page.getByRole('button', { name: /^(Add person|Person hinzufügen)$/ }).click()
  await expect(page.getByRole('heading', { level: 1 })).toContainText(name)
}

/** Accessibility rules, and nothing that is wider than the screen. */
export async function checkPage(page: Page) {
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze()
  expect(result.violations.map((one) => [one.id, one.nodes.map((node) => node.html)])).toEqual([])
  // Not innerWidth: a phone zooms out if the page is too wide, and innerWidth grows with it.
  const width = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(width).toBeLessThanOrEqual(page.viewportSize()!.width)
  // No text may be squeezed until its letters stand below each other.
  const squeezed = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>('main *')]
    .filter((one) => {
      const text = [...one.childNodes].filter((part) => part.nodeType === 3).map((part) => part.textContent).join('').trim()
      const style = getComputedStyle(one)
      return text.length > 6 && one.offsetWidth < 3 * parseFloat(style.fontSize)
        && one.offsetHeight > 5 * parseFloat(style.fontSize)
    })
    .map((one) => one.textContent))
  expect(squeezed).toEqual([])
  // Nothing of the page may cover the navigation at the bottom of a phone, wherever it is scrolled to.
  // An open menu or dialog may.
  const covering = await page.evaluate(() => {
    const bar = [...document.querySelectorAll('nav')].find((one) => getComputedStyle(one).position === 'fixed')
    if (!bar?.offsetHeight) return []
    const before = scrollY
    const box = bar.getBoundingClientRect()
    const found = new Set<string>()
    for (let top = 0; top <= document.body.scrollHeight; top += 40) {
      scrollTo(0, top)
      for (const x of [20, 0.3 * innerWidth, 0.5 * innerWidth, innerWidth - 30])
        for (const y of [box.top + 6, box.bottom - 6]) {
          const one = document.elementFromPoint(x, y)
          if (one?.closest('main')) found.add(one.outerHTML.slice(0, 120))
        }
    }
    scrollTo(0, before)
    return [...found]
  })
  expect(covering).toEqual([])
}
