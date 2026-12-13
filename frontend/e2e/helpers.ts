import { expect, type APIRequestContext, type Page } from '@playwright/test'

export const SITE = 'site-a'

/** The ontology and data live in one in-memory backend for the whole run: names must not clash. */
export const unique = (name: string) => `${name} ${Math.random().toString(36).slice(2, 7)}`

type Attr = { label: string; datatype: string }

/** Builds and publishes a class through the API, so a test can focus on the feature it checks. */
export async function publishedClass(request: APIRequestContext, label: string, attrs: Attr[]) {
  const ok = async (r: Awaited<ReturnType<APIRequestContext['post']>>) => {
    expect(r.ok(), await r.text()).toBeTruthy()
    return r.json()
  }
  const { uri } = await ok(await request.post('/api/ontology/classes', { data: { label } }))
  const attributes: Record<string, string> = {}
  for (const a of attrs) {
    const created = await ok(
      await request.post(`/api/ontology/classes/attributes?class_uri=${encodeURIComponent(uri)}`, { data: a }),
    )
    attributes[a.label] = created.uri
  }
  await ok(await request.post('/api/ontology/publish', { data: { note: `e2e: ${label}` } }))
  return { uri, attributes }
}

export async function createInstance(
  request: APIRequestContext,
  classUri: string,
  values: Record<string, unknown>,
): Promise<string> {
  const r = await request.post(`/api/sites/${SITE}/instances`, { data: { class_uri: classUri, values } })
  expect(r.ok(), await r.text()).toBeTruthy()
  return (await r.json()).uri
}

/** Opens the "Review and publish" dialog on the current page and publishes. */
export async function publishDraft(page: Page, note = '') {
  await page.getByRole('button', { name: 'Review and publish' }).click()
  if (note) await page.locator('#publish-note').fill(note)
  await page.getByRole('button', { name: 'Publish', exact: true }).click()
  await expect(page.getByText(/Published version \d+/)).toBeVisible()
}

export async function chooseClass(page: Page, label: string) {
  await page.goto('/instances')
  await page.locator('#class-select').selectOption({ label })
}
