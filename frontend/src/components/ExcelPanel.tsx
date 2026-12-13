import { Button, FileUploaderButton, InlineNotification } from '@carbon/react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, ApiError, type ExcelReport } from '../api'
import { useAuth } from '../auth'

type Props = { classUri: string; className: string }

const MAX_SHOWN = 20

export default function ExcelPanel({ classUri, className }: Props) {
  const qc = useQueryClient()
  const canEdit = useAuth().me.can_edit_data
  const [file, setFile] = useState<File | null>(null)
  const [report, setReport] = useState<ExcelReport | null>(null)
  const [error, setError] = useState<string | null>(null)

  const fail = (e: unknown) => setError(e instanceof ApiError ? e.message : String(e))
  const slug = className.toLowerCase().replace(/[^a-z0-9]+/g, '-')

  const download = useMutation({
    mutationFn: ({ template }: { template: boolean }) =>
      api.excelDownload(classUri, template, `${slug}${template ? '-template' : ''}.xlsx`),
    onError: fail,
  })
  const run = useMutation({
    mutationFn: (apply: boolean) => api.excelImport(classUri, file!, apply),
    onSuccess: (r) => {
      setError(null)
      setReport(r)
      if (r.applied) qc.invalidateQueries({ queryKey: ['instances'] })
    },
    onError: fail,
  })

  const pick = (f: File | undefined) => {
    setFile(f ?? null)
    setReport(null)
    setError(null)
  }
  const clean = report && report.errors.length === 0 && !report.applied

  return (
    <section className="stack">
      <h4>Excel</h4>
      <div className="row">
        <Button size="sm" kind="tertiary" onClick={() => download.mutate({ template: true })}>
          Download template
        </Button>
        <Button size="sm" kind="tertiary" onClick={() => download.mutate({ template: false })}>
          Export data
        </Button>
      </div>
      {error && <InlineNotification kind="error" title={error} hideCloseButton lowContrast />}

      {canEdit && (
        <>
          <p>
            Rows with an Instance ID update that instance; rows without one create a new instance. An empty cell means
            no value. Columns starting with → are relations: list the targets by their first attribute (or Instance ID)
            separated by ;. The cell is the full list, and the targets must already exist. If any row has an error,
            nothing is imported.
          </p>
          <FileUploaderButton
            labelText={file ? file.name : 'Choose .xlsx file'}
            buttonKind="tertiary"
            size="sm"
            accept={['.xlsx']}
            disableLabelChanges
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => pick(e.target.files?.[0])}
          />
          {file && (
            <div className="row">
              <Button size="sm" kind="secondary" disabled={run.isPending} onClick={() => run.mutate(false)}>
                Check file
              </Button>
              <Button size="sm" disabled={run.isPending || !clean} onClick={() => run.mutate(true)}>
                Import
              </Button>
            </div>
          )}
        </>
      )}

      {report && (
        <div className="stack">
          <InlineNotification
            kind={report.errors.length ? 'error' : report.applied ? 'success' : 'info'}
            hideCloseButton
            lowContrast
            title={
              report.errors.length
                ? `${report.errors.length} row(s) have errors: nothing was imported`
                : report.applied
                  ? 'Imported'
                  : 'The file is valid. Click Import to apply it.'
            }
            subtitle={`${report.rows} row(s): ${report.created} to create, ${report.updated} to update, ${report.unchanged} unchanged`}
          />
          {report.errors.slice(0, MAX_SHOWN).map((e) => (
            <InlineNotification
              key={`e${e.row}`}
              kind="error"
              hideCloseButton
              lowContrast
              title={`Row ${e.row}`}
              subtitle={e.messages.join('; ')}
            />
          ))}
          {report.errors.length > MAX_SHOWN && <p>…and {report.errors.length - MAX_SHOWN} more.</p>}
          {report.warnings.slice(0, MAX_SHOWN).map((w) => (
            <InlineNotification
              key={`w${w.row}`}
              kind="warning"
              hideCloseButton
              lowContrast
              title={`Row ${w.row}`}
              subtitle={w.messages.join('; ')}
            />
          ))}
        </div>
      )}
    </section>
  )
}
