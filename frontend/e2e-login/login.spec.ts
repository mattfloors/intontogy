import { expect, test, type Page } from '@playwright/test'

async function signIn(page: Page, user: string) {
  await page.goto('/')
  await page.locator('#username').fill(user)
  await page.locator('#password').fill(user) // the development realm uses the user name as password
  await page.locator('#kc-login').click()
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible()
}

test('an unauthenticated visitor is sent to the login page', async ({ page }) => {
  await page.goto('/ontology')
  await expect(page.locator('#kc-login')).toBeVisible()
  expect(page.url()).toContain('localhost:8080')
})

test('wrong credentials are refused', async ({ page }) => {
  await page.goto('/')
  await page.locator('#username').fill('admin')
  await page.locator('#password').fill('wrong')
  await page.locator('#kc-login').click()
  await expect(page.getByText(/Invalid username or password/)).toBeVisible()
})

test('the ontology admin can edit the ontology and sees its name and role', async ({ page }) => {
  await signIn(page, 'admin')
  await page.goto('/ontology')
  await expect(page.getByText('admin', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add class' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Review and publish' })).toBeVisible()
})

test('a data editor cannot edit the ontology but can use actions and instances', async ({ page }) => {
  await signIn(page, 'editor')
  await page.goto('/ontology')
  await expect(page.getByRole('heading', { name: 'Ontology' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add class' })).toHaveCount(0)
  await page.goto('/actions')
  await expect(page.getByRole('heading', { name: 'Run an action' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Action types' })).toHaveCount(0)
})

test('a viewer can read but sees no editing controls', async ({ page }) => {
  await signIn(page, 'viewer')
  await page.goto('/ontology')
  await expect(page.getByRole('heading', { name: 'Ontology' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add class' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Review and publish' })).toHaveCount(0)
  await page.goto('/instances')
  await expect(page.getByRole('heading', { name: 'Instances' })).toBeVisible()
})

test('the server refuses a write from a viewer even if the browser is asked directly', async ({ page }) => {
  await signIn(page, 'viewer')
  const status = await page.evaluate(async () => {
    const key = Object.keys(sessionStorage).find((k) => k.startsWith('oidc.user:'))!
    const token = JSON.parse(sessionStorage.getItem(key)!).access_token
    const r = await fetch('/api/ontology/classes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ label: 'Hacked' }),
    })
    return r.status
  })
  expect(status).toBe(403)
})

test('signing out returns to the login page', async ({ page }) => {
  await signIn(page, 'viewer')
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.locator('#kc-login')).toBeVisible()
})
