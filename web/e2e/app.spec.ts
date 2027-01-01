import { devices, expect } from '@playwright/test'
import { addPerson, checkPage, PASSWORD, setUp, test } from './server'

const SHOTS = process.env.SHOTS
const NEW = 'invented password two'

test('a household: invite, share, look at it, end access', async ({ server, open }) => {
  const admin = await open()
  await setUp(admin, server.code)
  await addPerson(admin, 'Alex Sample')

  await admin.goto('/settings/users')
  await admin.getByLabel('Name').fill('Robin')
  await admin.getByRole('button', { name: 'Create invitation' }).click()
  const link = await admin.getByLabel('Link', { exact: true }).inputValue()
  await admin.getByRole('button', { name: 'Copy link' }).click()
  await expect(admin.getByRole('dialog').getByRole('status')).toHaveText('Copied')
  await admin.keyboard.press('Escape')
  await expect(admin.getByText('Open invitations')).toBeVisible()

  const robin = await open({ locale: 'de-DE' })
  await robin.goto(link)
  await expect(robin.getByRole('heading', { level: 1 })).toHaveText('Willkommen, Robin')
  await robin.getByLabel('Neues Passwort').fill(PASSWORD)
  await robin.getByLabel('Passwort wiederholen').fill('something else here')
  await robin.getByRole('button', { name: 'Speichern und anmelden' }).click()
  await expect(robin.getByText('Die beiden Passwörter sind nicht gleich.')).toBeVisible()
  await robin.getByLabel('Passwort wiederholen').fill(PASSWORD)
  await robin.getByRole('button', { name: 'Speichern und anmelden' }).click()
  await expect(robin.getByRole('heading', { level: 1 })).toContainText('Wessen Ergebnisse')

  await admin.goto('/settings/people')
  await admin.getByRole('link', { name: /Alex Sample/ }).click()
  await admin.getByRole('button', { name: 'Share with someone' }).click()
  await admin.getByLabel('Name of the account').fill('Nobody')
  await admin.getByRole('button', { name: 'Share', exact: true }).click()
  await expect(admin.getByRole('alert')).toContainText('no active account')
  await admin.getByLabel('Name of the account').fill('robin')
  await admin.getByRole('button', { name: 'Share', exact: true }).click()
  await expect(admin.getByLabel('Access for Robin', { exact: true })).toHaveValue('view')

  // Robin may look, but not change anything.
  await robin.goto('/')
  await expect(robin.getByRole('heading', { level: 1 })).toHaveText(
    'Noch keine Ergebnisse für Alex Sample')
  await robin.goto('/settings/people')
  await robin.getByRole('link', { name: /Alex Sample/ }).click()
  await expect(robin.getByText('Admin teilt diese Ergebnisse mit dir.')).toBeVisible()
  await expect(robin.getByRole('button', { name: 'Speichern' })).toHaveCount(0)
  await expect(robin.getByText('6. Mai 1974')).toBeVisible()
  await robin.goto('/settings/users')
  await expect(robin.getByRole('heading', { level: 1 })).toHaveText('Konto')

  // With edit access Robin changes one field, and Admin's other change stays.
  await admin.getByLabel('Access for Robin', { exact: true }).selectOption('edit')
  await expect(admin.getByLabel('Access for Robin', { exact: true })).toBeEnabled()
  await robin.goto('/settings/people')
  await robin.getByRole('link', { name: /Alex Sample/ }).click()
  await robin.getByLabel('Größe in cm').fill('170,5')
  await expect(admin.getByLabel('Weight in kg')).toHaveCount(0)
  await admin.getByRole('button', { name: 'Save' }).click()
  await expect(admin.getByText('Saved')).toBeVisible()
  await robin.getByRole('button', { name: 'Speichern' }).click()
  await expect(robin.getByText('Gespeichert')).toBeVisible()
  await admin.reload()
  await expect(admin.getByLabel('Height in cm')).toHaveValue('170.5')
  await expect(admin.getByLabel('Weight in kg')).toHaveCount(0)
  await expect(admin.getByRole('link', { name: 'Weight is entered under Results → Weight.' })).toBeVisible()

  // Ended access takes effect in the open page.
  await robin.goto('/')
  await admin.getByRole('button', { name: 'Remove access for Robin' }).click()
  await expect(admin.getByLabel('Access for Robin', { exact: true })).toHaveCount(0)
  await robin.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await expect(robin.getByRole('heading', { level: 1 })).toHaveText(
    'Du hast keinen Zugriff mehr auf diese Person.')

  await admin.goto('/settings/activity')
  await expect(admin.getByText('Admin ended the access of Robin')).toBeVisible()
  await expect(admin.getByText('Alex Sample', { exact: true })).toHaveCount(0)
})

test('account: password, devices, language, theme, sign out', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await page.goto('/settings/account')
  await page.getByLabel('Language').selectOption('de')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Konto')
  await expect(page.locator('html')).toHaveAttribute('lang', 'de')
  await page.getByLabel('Sprache').selectOption('en')
  await page.getByLabel('Theme', { exact: true }).selectOption('light')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')

  const other = await open()
  await other.goto('/')
  await other.getByLabel('Name').fill('admin')
  await other.getByLabel('Password').fill('wrong password here')
  await other.getByRole('button', { name: 'Sign in' }).click()
  await expect(other.getByRole('alert')).toHaveText('Name or password is wrong.')
  await other.getByLabel('Password').fill(PASSWORD)
  await other.getByRole('button', { name: 'Sign in' }).click()
  await expect(other.getByRole('heading', { level: 1 })).toContainText('Whose results')

  await page.getByRole('button', { name: 'Change password' }).click()
  await page.getByLabel('Current password').fill(PASSWORD)
  await page.getByLabel('New password').fill(NEW)
  await page.getByLabel('Repeat password').fill(NEW)
  await page.getByRole('button', { name: 'Save' }).last().click()
  await expect(page.getByText('Password changed')).toBeVisible()
  await other.reload()
  await expect(other.getByRole('heading', { level: 1 })).toHaveText('Sign in')

  // Without a person, the menu at the top has the name of the account. A failure is not lost with the menu.
  const signOut = async () => {
    await page.getByRole('button', { name: 'Signed in as Admin' }).click()
    await page.getByRole('menuitem', { name: /^Sign out/ }).click()
  }
  await page.route('**/api/sign-out', (route) => route.abort())
  await signOut()
  await expect(page.getByRole('alert').filter({ hasText: /./ })).toBeVisible()
  await page.unroute('**/api/sign-out')
  await signOut()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Sign in')
})

test('backup: save, download, delete, add the file and restore it', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  await page.goto('/settings/backup')
  await expect(page.getByText('There is no backup yet.')).toBeVisible()
  await page.getByRole('button', { name: 'Save a backup now' }).click()
  const row = page.getByRole('listitem').filter({ hasText: 'MB' })
  await expect(row).toHaveCount(1)
  await checkPage(page)

  await row.getByRole('button', { name: /^Download/ }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Your password').fill('something else here')
  await dialog.getByRole('button', { name: 'Download' }).click()
  await expect(dialog.getByRole('alert')).toHaveText('Your password is wrong.')
  await checkPage(page)
  await dialog.getByLabel('Your password').fill(PASSWORD)
  const [download] = await Promise.all([
    page.waitForEvent('download'), dialog.getByRole('button', { name: 'Download' }).click()])
  expect(download.suggestedFilename()).toMatch(/^blutbild-.*-backup\.zip$/)
  const file = await download.path()
  await expect(dialog).toHaveCount(0)

  await row.getByRole('button', { name: /^Delete/ }).click()
  await dialog.getByRole('button', { name: 'Delete' }).click()
  await expect(row).toHaveCount(0)
  await addPerson(page, 'Robin Sample')
  await page.goto('/settings/backup')
  await page.getByTestId('backup').setInputFiles({
    name: 'wrong.zip', mimeType: 'application/zip', buffer: Buffer.from('no zip') })
  await expect(page.getByText('This file is not a backup of this app.')).toBeVisible()
  await page.getByTestId('backup').setInputFiles(file)
  await expect(page.getByText('The file was added to the list.')).toBeVisible()

  const second = await page.context().newPage()
  await second.goto('/settings/account')
  await row.getByRole('button', { name: /^Restore/ }).click()
  await dialog.getByLabel('Your password').fill(PASSWORD)
  await dialog.getByRole('button', { name: 'Restore' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Sign in', { timeout: 20_000 })
  await expect(page.getByText('The backup was restored.')).toBeVisible()
  await checkPage(page)
  await second.reload()
  await expect(second.getByRole('heading', { level: 1 })).toHaveText('Sign in')

  await page.getByLabel('Name').fill('Admin')
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Backup')
  await expect(page.getByText('Saved by the app before a restore')).toBeVisible()
  await page.goto('/settings/people')
  await expect(page.getByRole('link', { name: /Alex Sample/ })).toBeVisible()
  await expect(page.getByRole('link', { name: /Robin Sample/ })).toHaveCount(0)
})

test('admins are told when the connection is not encrypted', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await page.goto('/settings/users')
  await expect(page.getByText('This connection is not encrypted.')).toHaveCount(0)
  // The same server under the name of a computer in the home network.
  await page.context().route('http://nas.test/**', async (route) => {
    const url = route.request().url().replace('http://nas.test', server.url)
    await route.fulfill({ response: await route.fetch({ url }) })
  })
  const [cookie] = await page.context().cookies()
  await page.context().addCookies([{ name: cookie!.name, value: cookie!.value, url: 'http://nas.test' }])
  await page.goto('http://nas.test/settings/users')
  await expect(page.getByText('This connection is not encrypted.')).toBeVisible()
})

test('several people: each tab keeps its person', async ({ server, open }) => {
  const page = await open()
  await setUp(page, server.code)
  await addPerson(page, 'Alex Sample')
  await addPerson(page, 'Robin Sample')
  const second = await page.context().newPage()
  await second.goto('/')
  await expect(second.getByRole('heading', { level: 1 })).toContainText('Robin Sample')
  await second.getByRole('link', { name: 'Results' }).click()
  await second.getByRole('button', { name: /^Person:/ }).click()
  await second.getByRole('menuitemradio', { name: /Alex Sample/ }).click()
  await expect(second.getByRole('heading', { level: 1 })).toHaveText('Results')
  await expect(second.getByRole('button', { name: /^Person: Alex Sample/ })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Robin Sample')
  await second.goto('/settings/people')
  await second.getByRole('link', { name: /Alex Sample/ }).click()
  await second.getByRole('button', { name: 'Delete person' }).click()
  await second.getByLabel(/Type “Alex Sample”/).fill('Alex Sample')
  await second.getByRole('button', { name: 'Delete person' }).last().click()
  await expect(second.getByRole('link', { name: /Alex Sample/ })).toHaveCount(0)
})

for (const [name, options] of [
  ['desktop, English, dark', { viewport: { width: 1280, height: 900 } }],
  ['phone, German, light', { ...devices['iPhone SE'], locale: 'de-DE', colorScheme: 'light' }],
] as const) {
  test(`every page is accessible and fits: ${name}`, async ({ server, open }) => {
    test.setTimeout(120_000)
    const { defaultBrowserType: _, ...rest } = { defaultBrowserType: '', ...options }
    const page = await open(rest)
    const shoot = async (title: string) => {
      await checkPage(page)
      if (SHOTS)
        await page.screenshot({ path: `${SHOTS}/${name.split(',')[0]}-${title}.png`, fullPage: true })
    }
    await page.goto('/')
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await shoot('setup')
    await setUp(page, server.code, 'Administratorin mit langem Namen')
    await shoot('welcome')
    await page.getByRole('button', { name: /^(Signed in as|Angemeldet als)/ }).click()
    await expect(page.getByRole('menu')).toBeVisible()
    await shoot('account-menu')
    await addPerson(page, 'Alexandra-Marie Sample-Musterfrau')
    const base = new URL(page.url()).pathname.replace(/\/overview$/, '')
    for (const screen of ['overview', 'risks', 'results', 'reports', 'assistant']) {
      await page.goto(`${base}/${screen}`)
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
      await shoot(screen)
    }
    await page.getByRole('button', { name: /^Person:/ }).click()
    await expect(page.getByRole('menu')).toBeVisible()
    await shoot('person-menu')
    for (const part of ['', '/account', `/people${base.slice(2)}`, '/about', '/users', '/backup', '/activity']) {
      await page.goto(`/settings${part}`)
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
      await page.waitForLoadState('networkidle')
      await shoot(`settings${part.split('/').slice(0, 2).join('-')}`)
    }
    await page.goto('/settings/users')
    await page.getByRole('textbox', { name: 'Name' }).fill('Robin')
    await page.getByRole('button', { name: /Create invitation|Einladung erstellen/ }).click()
    await expect(page.getByRole('dialog')).toBeVisible()
    await shoot('invitation')
    await page.goto('/link#wrong')
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await shoot('link-invalid')
  })
}
