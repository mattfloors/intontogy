import { expect, test } from '@playwright/test'
import { chooseClass, createInstance, publishDraft, publishedClass, unique } from './helpers'

test('define a class and an attribute, publish, then create an instance', async ({ page }) => {
  const cls = unique('Pump')
  await page.goto('/ontology')

  await page.getByLabel('New root class').fill(cls)
  await page.getByRole('button', { name: 'Add class' }).click()
  await page.getByText(cls, { exact: true }).click()

  await page.locator('#attr-label').fill('Tag')
  await page.getByRole('button', { name: 'Add attribute' }).click()
  await expect(page.getByText('Tag (string)')).toBeVisible()
  await expect(page.getByText('Draft', { exact: true })).toBeVisible()

  await publishDraft(page, 'first model')
  await expect(page.getByText('Published', { exact: true })).toBeVisible()

  await chooseClass(page, cls)
  await page.getByLabel('Tag (string)').fill('P-101')
  await page.getByRole('button', { name: 'Create' }).click()
  await expect(page.getByText('Instance created')).toBeVisible()
  await expect(page.getByRole('cell', { name: 'P-101' })).toBeVisible()
})

test('a missing required value saves the instance but warns', async ({ page }) => {
  const cls = unique('Tank')
  await page.goto('/ontology')
  await page.getByLabel('New root class').fill(cls)
  await page.getByRole('button', { name: 'Add class' }).click()
  await page.getByText(cls, { exact: true }).click()
  await page.locator('#attr-label').fill('Tag')
  await page.getByText('Required (a missing value only warns)').click()
  await page.getByRole('button', { name: 'Add attribute' }).click()
  await publishDraft(page)

  await chooseClass(page, cls)
  await page.getByRole('button', { name: 'Create' }).click()
  await expect(page.getByText('Instance created')).toBeVisible()
  await expect(page.getByText(/a value is required/)).toBeVisible()
})

test('deleting an attribute that has data is refused with the reason', async ({ page }) => {
  const cls = unique('Valve')
  await page.goto('/ontology')
  await page.getByLabel('New root class').fill(cls)
  await page.getByRole('button', { name: 'Add class' }).click()
  await page.getByText(cls, { exact: true }).click()
  await page.locator('#attr-label').fill('Tag')
  await page.getByRole('button', { name: 'Add attribute' }).click()
  await publishDraft(page)

  await chooseClass(page, cls)
  await page.getByLabel('Tag (string)').fill('V-1')
  await page.getByRole('button', { name: 'Create' }).click()
  await expect(page.getByText('Instance created')).toBeVisible()

  await page.goto('/ontology')
  await page.getByText(cls, { exact: true }).click()
  await page.getByRole('button', { name: 'Delete' }).nth(1).click() // the attribute's, not the class's
  await expect(page.getByText('1 stored value(s). Deprecate it instead.')).toBeVisible()
})

test('choosing the identifier attribute changes how instances are named', async ({ page, request }) => {
  const cls = unique('Pump')
  const { uri, attributes } = await publishedClass(request, cls, [
    { label: 'Tag', datatype: 'string' },
    { label: 'Serial', datatype: 'string' },
  ])
  await createInstance(request, uri, { [attributes.Tag]: 'P-1', [attributes.Serial]: 'SN-777' })

  await chooseClass(page, cls)
  await expect(page.locator('#instance-select option', { hasText: 'P-1' })).toHaveCount(1) // first attribute by default

  await page.goto('/ontology')
  await page.getByText(cls, { exact: true }).click()
  await page.getByRole('button', { name: 'Edit' }).nth(2).click() // class, Tag, then Serial
  const open = page.locator('.cds--modal.is-visible') // closed modals of the other attributes are in the page too
  await open.getByText(/Identifier: names the instances/).click()
  await open.getByRole('button', { name: 'Save to draft' }).click()
  await expect(page.getByText('Serial (string) · identifier')).toBeVisible()
  await publishDraft(page)

  await chooseClass(page, cls)
  await expect(page.locator('#instance-select option', { hasText: 'SN-777' })).toHaveCount(1)
})
