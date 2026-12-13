import { expect, test } from '@playwright/test'
import { chooseClass, publishedClass, unique } from './helpers'

const FIXTURES = new URL('./fixtures/', import.meta.url).pathname

test('check a workbook, then import it', async ({ page, request }) => {
  const cls = unique('Pump')
  await publishedClass(request, cls, [
    { label: 'Tag', datatype: 'string' },
    { label: 'Power', datatype: 'decimal' },
  ])
  await chooseClass(page, cls)

  await page.locator('input[type=file]').setInputFiles(`${FIXTURES}pumps.xlsx`)
  await page.getByRole('button', { name: 'Check file' }).click()
  await expect(page.getByText('The file is valid. Click Import to apply it.')).toBeVisible()
  await expect(page.getByText('2 row(s): 2 to create')).toBeVisible()
  await expect(page.getByRole('cell', { name: 'P-1' })).toHaveCount(0) // checking writes nothing

  await page.getByRole('button', { name: 'Import', exact: true }).click()
  await expect(page.getByText('Imported', { exact: true })).toBeVisible()
  await expect(page.getByRole('cell', { name: 'P-1' })).toBeVisible()
  await expect(page.getByRole('cell', { name: 'P-2' })).toBeVisible()
})

test('a bad row blocks the whole file and names the row', async ({ page, request }) => {
  const cls = unique('Pump')
  await publishedClass(request, cls, [
    { label: 'Tag', datatype: 'string' },
    { label: 'Power', datatype: 'decimal' },
  ])
  await chooseClass(page, cls)

  await page.locator('input[type=file]').setInputFiles(`${FIXTURES}pumps-bad.xlsx`)
  await page.getByRole('button', { name: 'Check file' }).click()
  await expect(page.getByText('1 row(s) have errors: nothing was imported')).toBeVisible()
  await expect(page.getByText('Row 3')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Import', exact: true })).toBeDisabled()
  await expect(page.getByRole('cell', { name: 'P-1' })).toHaveCount(0)
})

test('the template downloads as an .xlsx file', async ({ page, request }) => {
  const cls = unique('Pump')
  await publishedClass(request, cls, [{ label: 'Tag', datatype: 'string' }])
  await chooseClass(page, cls)

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: 'Download template' }).click(),
  ])
  expect(download.suggestedFilename()).toMatch(/template\.xlsx$/)
})
