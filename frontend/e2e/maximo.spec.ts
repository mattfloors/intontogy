import { expect, test } from '@playwright/test'
import { publishDraft } from './helpers'

test('prepare the ontology, publish it, import the sample plant, and import again with no changes', async ({ page }) => {
  await page.goto('/maximo')
  await expect(page.getByText('Not ready')).toBeVisible()
  await page.getByRole('button', { name: 'Prepare ontology' }).click()
  await expect(page.getByText(/Added \d+ element\(s\) to the draft/)).toBeVisible()

  await page.getByRole('link', { name: 'Go to the Ontology page' }).click()
  await expect(page.getByText('Draft', { exact: true })).toBeVisible()
  await publishDraft(page, 'Maximo elements')

  await page.goto('/maximo')
  await expect(page.getByRole('button', { name: /Ready: the published ontology/ })).toBeVisible()
  // a preview shows the numbers without importing anything
  await page.getByRole('button', { name: 'Preview' }).click()
  await expect(page.getByRole('heading', { name: 'Preview for PLANT1: nothing was changed' })).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('row', { name: /Assets/ })).toContainText('13')

  await page.getByRole('button', { name: 'Import', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Result for PLANT1' })).toBeVisible({ timeout: 30_000 })
  const assets = page.getByRole('row', { name: /Assets/ })
  await expect(assets).toContainText('13')
  await expect(page.getByText(/Links: \d+ added, 0 removed, 0 errors\./)).toBeVisible()

  await page.getByRole('button', { name: 'Import', exact: true }).click()
  await expect(page.getByText('Links: 0 added, 0 removed, 0 errors.')).toBeVisible({ timeout: 30_000 })
})
