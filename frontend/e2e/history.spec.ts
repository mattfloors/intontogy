import { expect, test } from '@playwright/test'
import { unique } from './helpers'

test('every publish is listed and two versions can be compared', async ({ page }) => {
  const cls = unique('Heat exchanger')
  const note1 = unique('first')
  const note2 = unique('second')

  await page.goto('/ontology')
  await page.getByLabel('New root class').fill(cls)
  await page.getByRole('button', { name: 'Add class' }).click()
  await page.getByRole('button', { name: 'Review and publish' }).click()
  await page.locator('#publish-note').fill(note1)
  await page.getByRole('button', { name: 'Publish', exact: true }).click()
  await expect(page.getByText(/Published version \d+/)).toBeVisible()

  await page.getByText(cls, { exact: true }).click()
  await page.locator('#attr-label').fill('Area')
  await page.getByRole('button', { name: 'Add attribute' }).click()
  await page.getByRole('button', { name: 'Review and publish' }).click()
  await page.locator('#publish-note').fill(note2)
  await page.getByRole('button', { name: 'Publish', exact: true }).click()
  await expect(page.getByText(/Published version \d+/).last()).toBeVisible()

  await page.goto('/history')
  await expect(page.getByText(note1)).toBeVisible()
  await expect(page.getByText(note2)).toBeVisible()
  // by default the newest version is compared with the one before it
  await expect(page.getByText('attribute: Area')).toBeVisible()
  await expect(page.getByText('added', { exact: true }).first()).toBeVisible()
})

test('an old version can be restored as a draft and published as a new version', async ({ page }) => {
  const cls = unique('Separator')
  const note = unique('with area')

  await page.goto('/ontology')
  await page.getByLabel('New root class').fill(cls)
  await page.getByRole('button', { name: 'Add class' }).click()
  await page.getByRole('button', { name: 'Review and publish' }).click()
  await page.getByRole('button', { name: 'Publish', exact: true }).click()
  await expect(page.getByText(/Published version \d+/)).toBeVisible()

  await page.getByText(cls, { exact: true }).click()
  await page.locator('#attr-label').fill('Capacity')
  await page.getByRole('button', { name: 'Add attribute' }).click()
  await page.getByRole('button', { name: 'Review and publish' }).click()
  await page.locator('#publish-note').fill(note)
  await page.getByRole('button', { name: 'Publish', exact: true }).click()
  await expect(page.getByText(/Published version \d+/).last()).toBeVisible()

  // restore the version just before the last one: the class without the attribute
  await page.goto('/history')
  const rows = page.getByRole('row')
  await rows.nth(2).getByRole('button', { name: 'Restore as draft' }).click()
  await expect(page.getByText(/Version \d+ is now a draft/)).toBeVisible()

  await page.getByRole('link', { name: 'Go to the Ontology page' }).click()
  await expect(page.getByText('Draft', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Review and publish' }).click()
  await expect(page.getByText('Capacity')).toBeVisible() // listed as removed
  await page.getByRole('button', { name: 'Publish', exact: true }).click()
  await expect(page.getByText(/Published version \d+/)).toBeVisible()

  await page.goto('/history')
  await expect(page.getByText(/Restored from version \d+/).first()).toBeVisible()
})
