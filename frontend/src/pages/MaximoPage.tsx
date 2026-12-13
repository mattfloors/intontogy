import {
  Button,
  InlineNotification,
  Select,
  SelectItem,
  StructuredListBody,
  StructuredListCell,
  StructuredListHead,
  StructuredListRow,
  StructuredListWrapper,
  Tag,
} from '@carbon/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError, type ImportReport, type PrepareResult } from '../api'
import { useAuth } from '../auth'

const OBJECT_NAMES: Record<string, string> = { LOCATION: 'Locations', ASSET: 'Assets', WORKORDER: 'Work orders' }

export default function MaximoPage() {
  const qc = useQueryClient()
  const { me } = useAuth()
  const status = useQuery({ queryKey: ['maximo-status'], queryFn: api.maximoStatus })
  const [maximoSite, setMaximoSite] = useState('')
  const [prepared, setPrepared] = useState<PrepareResult | null>(null)
  const [report, setReport] = useState<ImportReport | null>(null)
  const [error, setError] = useState<string | null>(null)

  const fail = (e: unknown) => setError(e instanceof ApiError ? e.message : String(e))
  const prepare = useMutation({
    mutationFn: api.maximoPrepare,
    onSuccess: (r) => {
      setError(null)
      setPrepared(r)
      qc.invalidateQueries({ queryKey: ['classes'] })
      qc.invalidateQueries({ queryKey: ['describe'] })
    },
    onError: fail,
  })
  const run = useMutation({
    mutationFn: (commit: boolean) => api.maximoImport(maximoSite || status.data!.maximo_sites[0], commit),
    onSuccess: (r) => {
      setError(null)
      setReport(r)
      if (r.committed) qc.invalidateQueries({ queryKey: ['instances'] })
    },
    onError: fail,
  })

  const s = status.data
  return (
    <div className="stack">
      <h1>Maximo</h1>
      <p>
        Read-only import. Maximo stays the master: running the import again updates what changed in Maximo and
        never deletes anything.
      </p>
      {status.isError && <InlineNotification kind="error" title={String(status.error.message)} hideCloseButton lowContrast />}
      {error && <InlineNotification kind="error" title={error} hideCloseButton lowContrast />}

      {s && (
        <section className="stack">
          <h4>Source</h4>
          <p>{s.source}</p>
          <p>
            {s.counts.locations} locations, {s.counts.classifications} classifications, {s.counts.assets} assets,{' '}
            {s.counts.workorders} work orders
          </p>

          <h4>1. Ontology</h4>
          {s.ready ? (
            <Tag type="green">Ready: the published ontology has everything the import needs</Tag>
          ) : (
            <>
              <Tag type="red">Not ready</Tag>
              <p>
                The published ontology lacks {s.missing.length} element(s), for example: {s.missing.slice(0, 4).join('; ')}
                {s.missing.length > 4 ? '…' : ''}
              </p>
              {me.can_edit_ontology ? (
                <Button onClick={() => prepare.mutate()} disabled={prepare.isPending}>
                  Prepare ontology
                </Button>
              ) : (
                <p>An ontology admin needs to prepare it.</p>
              )}
            </>
          )}
          {prepared && prepared.created.length > 0 && (
            <InlineNotification
              kind="success"
              lowContrast
              hideCloseButton
              title={`Added ${prepared.created.length} element(s) to the draft`}
              subtitle="Review and publish them in the Ontology page, then import."
            />
          )}
          {prepared && prepared.created.length === 0 && <p>Nothing to add: the ontology already has everything.</p>}
          {prepared && prepared.created.length > 0 && (
            <p>
              <Link to="/ontology">Go to the Ontology page</Link> to review and publish.
            </p>
          )}

          <h4>2. Import</h4>
          {me.can_edit_data ? (
            <>
              <Select id="maximo-site" labelText="Maximo site" value={maximoSite} onChange={(e) => setMaximoSite(e.target.value)}>
                {s.maximo_sites.map((m) => (
                  <SelectItem key={m} value={m} text={m} />
                ))}
              </Select>
              <div className="row">
                <Button kind="secondary" disabled={!s.ready || run.isPending} onClick={() => run.mutate(false)}>
                  Preview
                </Button>
                <Button disabled={!s.ready || run.isPending} onClick={() => run.mutate(true)}>
                  {run.isPending ? 'Working…' : 'Import'}
                </Button>
              </div>
              {!s.ready && <p>Publish the prepared ontology first.</p>}
            </>
          ) : (
            <p>You need the data editor role to import.</p>
          )}
        </section>
      )}

      {report && (
        <section className="stack">
          <h4>{report.committed ? `Result for ${report.maximo_site}` : `Preview for ${report.maximo_site}: nothing was changed`}</h4>
          <StructuredListWrapper isCondensed aria-label="Import result">
            <StructuredListHead>
              <StructuredListRow head>
                <StructuredListCell head>Object</StructuredListCell>
                <StructuredListCell head>Created</StructuredListCell>
                <StructuredListCell head>Updated</StructuredListCell>
                <StructuredListCell head>Unchanged</StructuredListCell>
                <StructuredListCell head>Errors</StructuredListCell>
              </StructuredListRow>
            </StructuredListHead>
            <StructuredListBody>
              {Object.entries(report.objects).map(([name, r]) => (
                <StructuredListRow key={name}>
                  <StructuredListCell>{OBJECT_NAMES[name] ?? name}</StructuredListCell>
                  <StructuredListCell>{r.created}</StructuredListCell>
                  <StructuredListCell>{r.updated}</StructuredListCell>
                  <StructuredListCell>{r.unchanged}</StructuredListCell>
                  <StructuredListCell>{r.errors}</StructuredListCell>
                </StructuredListRow>
              ))}
            </StructuredListBody>
          </StructuredListWrapper>
          <p>
            Links: {report.links.added} added, {report.links.removed} removed, {report.links.errors} errors.
            {report.missing_in_source > 0 &&
              ` ${report.missing_in_source} instance(s) are no longer in Maximo; they were kept.`}
          </p>
          {report.problems.map((p, i) => (
            <InlineNotification key={i} kind="warning" title={p} hideCloseButton lowContrast />
          ))}
        </section>
      )}
    </div>
  )
}
