import { expect, test, type Page } from '@playwright/test'
import { createInstance, publishDraft, publishedClass, SITE, unique } from './helpers'

async function openNewAction(page: Page, name: string) {
  await page.goto('/actions')
  await page.getByRole('button', { name: 'New action type' }).click()
  await page.locator('#action-label').fill(name)
}

async function saveAction(page: Page) {
  await page.getByRole('button', { name: 'Save to draft' }).click()
  await expect(page.locator('#action-label')).toHaveCount(0) // the editor closed: it was accepted
}

test('define an action with a condition, preview it, run it, and see the condition stop a second run', async ({ page, request }) => {
  const cls = unique('Pump')
  const name = unique('Decommission')
  const { uri, attributes } = await publishedClass(request, cls, [
    { label: 'Tag', datatype: 'string' },
    { label: 'Status', datatype: 'string' },
  ])
  const pump = await createInstance(request, uri, { [attributes.Tag]: 'P-1', [attributes.Status]: 'OPERATING' })

  await openNewAction(page, name)
  await page.getByRole('button', { name: 'Add parameter' }).click()
  await page.locator('#param-label-0').fill('Pump')
  await page.locator('#param-kind-0').selectOption('instance')
  await page.locator('#param-class-0').selectOption({ label: cls })

  await page.getByRole('button', { name: 'Add condition' }).click()
  await page.locator('#crit-param-0').selectOption({ label: 'Pump' })
  await page.locator('#crit-attr-0').selectOption({ label: 'Status' })
  await page.locator('#crit-value-0').fill('OPERATING')
  await page.locator('#crit-msg-0').fill('Only operating pumps can be decommissioned')

  await page.getByRole('button', { name: '+ Change an instance' }).click()
  await page.locator('#rule-target-0').selectOption({ label: 'Pump' })
  await page.getByRole('button', { name: 'Add a value to set' }).click()
  await page.locator('#set-attr-0-0').selectOption({ label: 'Status (string)' })
  await page.locator('#set-from-0-0').selectOption('value')
  await page.locator('#set-value-0-0').fill('DECOMMISSIONED')
  await saveAction(page)

  await publishDraft(page, 'decommission action')

  await page.locator('#action-choose').selectOption({ label: name })
  await page.locator('select[id^="run-"]').selectOption({ index: 1 })

  await page.getByRole('button', { name: 'Preview' }).click()
  await expect(page.getByText('Preview only: nothing was changed')).toBeVisible()
  await expect(page.getByText(/Updated P-1/)).toBeVisible()
  const before = await (await request.get(`/api/sites/${SITE}/instances?class_uri=${encodeURIComponent(uri)}`)).json()
  expect(before[0].values[attributes.Status]).toBe('OPERATING')

  await page.getByRole('button', { name: 'Run', exact: true }).click()
  await expect(page.getByText('Done', { exact: true })).toBeVisible()
  const after = await (await request.get(`/api/sites/${SITE}/instances?class_uri=${encodeURIComponent(uri)}`)).json()
  expect(after[0].values[attributes.Status]).toBe('DECOMMISSIONED')

  // the form was reset by the successful run: choose the same pump again
  await page.locator('select[id^="run-"]').selectOption({ index: 1 })
  await page.getByRole('button', { name: 'Run', exact: true }).click()
  await expect(page.getByText('Only operating pumps can be decommissioned')).toBeVisible()
  expect(pump).toBeTruthy()
})

test('an action that moves links from one instance to another', async ({ page, request }) => {
  const pumpCls = unique('Pump')
  const areaCls = unique('Area')
  const name = unique('Hand over')
  const pump = await publishedClass(request, pumpCls, [{ label: 'Tag', datatype: 'string' }])
  const area = await publishedClass(request, areaCls, [{ label: 'Code', datatype: 'string' }])
  const rel = await (
    await request.post(`/api/ontology/classes/relations?class_uri=${encodeURIComponent(pump.uri)}`, {
      data: { label: 'located at', range_uri: area.uri },
    })
  ).json()
  await request.post('/api/ontology/publish')
  const p1 = await createInstance(request, pump.uri, { [pump.attributes.Tag]: 'P-1' })
  const p2 = await createInstance(request, pump.uri, { [pump.attributes.Tag]: 'P-2' })
  const a1 = await createInstance(request, area.uri, { [area.attributes.Code]: 'A-1' })
  expect((await request.post(`/api/sites/${SITE}/links`, { data: { source: p1, relation: rel.uri, target: a1, values: {} } })).ok()).toBeTruthy()

  await openNewAction(page, name)
  for (const [i, label] of ['Old pump', 'New pump'].entries()) {
    await page.getByRole('button', { name: 'Add parameter' }).click()
    await page.locator(`#param-label-${i}`).fill(label)
    await page.locator(`#param-kind-${i}`).selectOption('instance')
    await page.locator(`#param-class-${i}`).selectOption({ label: pumpCls })
  }
  await page.getByRole('button', { name: '+ Copy or move links to another instance' }).click()
  await page.locator('#rule-source-0').selectOption({ label: 'Old pump' })
  await page.locator('#rule-relation-0').selectOption({ label: `located at → ${areaCls}` })
  await page.locator('#rule-target-0').selectOption({ label: 'New pump' })
  await saveAction(page)
  await publishDraft(page)

  await page.locator('#action-choose').selectOption({ label: name })
  const selects = page.locator('select[id^="run-"]')
  await selects.nth(0).selectOption({ label: 'P-1' })
  await selects.nth(1).selectOption({ label: 'P-2' })
  await page.getByRole('button', { name: 'Run', exact: true }).click()
  await expect(page.getByText('Done', { exact: true })).toBeVisible()
  await expect(page.getByText(/Moved 1 'located at' link\(s\) from P-1 to P-2/)).toBeVisible()

  const moved = await (await request.get(`/api/sites/${SITE}/relations?instance=${encodeURIComponent(p2)}`)).json()
  expect(moved.map((r: { other: string }) => r.other)).toEqual([a1])
  expect(await (await request.get(`/api/sites/${SITE}/relations?instance=${encodeURIComponent(p1)}`)).json()).toEqual([])
})

test('an invalid action is explained and not saved', async ({ page }) => {
  await openNewAction(page, unique('Empty'))
  await page.getByRole('button', { name: 'Save to draft' }).click()
  await expect(page.getByText(/at least one rule/)).toBeVisible()
  await expect(page.locator('#action-label')).toBeVisible() // still open
})
