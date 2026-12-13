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
import { api, ApiError, type OntologyVersion } from '../api'
import { useAuth } from '../auth'

const TAG = { added: 'green', changed: 'blue', removed: 'red' } as const

function when(v: OntologyVersion) {
  return v.at ? new Date(v.at).toLocaleString() : '—'
}

export default function HistoryPage() {
  const qc = useQueryClient()
  const canRestore = useAuth().me.can_edit_ontology
  const versions = useQuery({ queryKey: ['versions'], queryFn: api.versions })
  const [restored, setRestored] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const restore = useMutation({
    mutationFn: api.restoreVersion,
    onSuccess: (_, version) => {
      setError(null)
      setRestored(version)
      for (const key of ['describe', 'classes', 'actions', 'preview']) qc.invalidateQueries({ queryKey: [key] })
    },
    onError: (e) => {
      setRestored(null)
      setError(e instanceof ApiError ? e.message : String(e))
    },
  })
  const [picked, setPicked] = useState<{ older?: number; newer?: number }>({})

  const list = versions.data ?? []
  // Default: compare the latest version with the one before it.
  const newer = picked.newer ?? list[0]?.version
  const older = picked.older ?? list[1]?.version

  const diff = useQuery({
    queryKey: ['version-diff', older, newer],
    queryFn: () => api.diffVersions(older!, newer!),
    enabled: older !== undefined && newer !== undefined,
  })

  const options = list.map((v) => <SelectItem key={v.version} value={String(v.version)} text={`Version ${v.version}`} />)

  return (
    <div className="stack">
      <h1>Version history</h1>
      {versions.isSuccess && list.length === 0 && <p>Nothing has been published yet.</p>}
      {error && <InlineNotification kind="error" title={error} hideCloseButton lowContrast />}
      {restored !== null && (
        <InlineNotification
          kind="success"
          hideCloseButton
          lowContrast
          title={`Version ${restored} is now a draft`}
          subtitle="Nothing is published yet: review the changes and publish them in the Ontology page."
        />
      )}
      {restored !== null && (
        <p>
          <Link to="/ontology">Go to the Ontology page</Link>
        </p>
      )}

      {list.length > 0 && (
        <StructuredListWrapper isCondensed aria-label="Versions">
          <StructuredListHead>
            <StructuredListRow head>
              <StructuredListCell head>Version</StructuredListCell>
              <StructuredListCell head>Published</StructuredListCell>
              <StructuredListCell head>By</StructuredListCell>
              <StructuredListCell head>Note</StructuredListCell>
              <StructuredListCell head>Changes</StructuredListCell>
              {canRestore && <StructuredListCell head> </StructuredListCell>}
            </StructuredListRow>
          </StructuredListHead>
          <StructuredListBody>
            {list.map((v) => (
              <StructuredListRow key={v.version}>
                <StructuredListCell>{v.version}</StructuredListCell>
                <StructuredListCell>{when(v)}</StructuredListCell>
                <StructuredListCell>{v.actor || '—'}</StructuredListCell>
                <StructuredListCell>{v.note || '—'}</StructuredListCell>
                <StructuredListCell>
                  {v.added > 0 && <Tag type="green">{v.added} added</Tag>}
                  {v.changed > 0 && <Tag type="blue">{v.changed} changed</Tag>}
                  {v.removed > 0 && <Tag type="red">{v.removed} removed</Tag>}
                </StructuredListCell>
                {canRestore && (
                  <StructuredListCell>
                    {v.version !== list[0].version && v.at && (
                      <Button size="sm" kind="ghost" disabled={restore.isPending} onClick={() => restore.mutate(v.version)}>
                        Restore as draft
                      </Button>
                    )}
                  </StructuredListCell>
                )}
              </StructuredListRow>
            ))}
          </StructuredListBody>
        </StructuredListWrapper>
      )}

      {list.length > 1 && (
        <section className="stack">
          <h4>Compare versions</h4>
          <div className="row">
            <Select
              id="diff-older"
              labelText="From"
              value={String(older ?? '')}
              onChange={(e) => setPicked({ ...picked, older: Number(e.target.value) })}
            >
              {options}
            </Select>
            <Select
              id="diff-newer"
              labelText="To"
              value={String(newer ?? '')}
              onChange={(e) => setPicked({ ...picked, newer: Number(e.target.value) })}
            >
              {options}
            </Select>
          </div>

          {diff.isError && <p>{String(diff.error.message)}</p>}
          {diff.data && diff.data.length === 0 && <p>No differences between these versions.</p>}
          {diff.data && diff.data.length > 0 && (
            <StructuredListWrapper isCondensed aria-label="Differences">
              <StructuredListHead>
                <StructuredListRow head>
                  <StructuredListCell head>Change</StructuredListCell>
                  <StructuredListCell head>Element</StructuredListCell>
                  <StructuredListCell head>What</StructuredListCell>
                </StructuredListRow>
              </StructuredListHead>
              <StructuredListBody>
                {diff.data.map((c) => (
                  <StructuredListRow key={c.uri}>
                    <StructuredListCell>
                      <Tag type={TAG[c.change]}>{c.change}</Tag>
                    </StructuredListCell>
                    <StructuredListCell>
                      {c.kind}: {c.label}
                      {c.owner ? ` (${c.owner})` : ''}
                    </StructuredListCell>
                    <StructuredListCell>{c.details.join('; ') || '—'}</StructuredListCell>
                  </StructuredListRow>
                ))}
              </StructuredListBody>
            </StructuredListWrapper>
          )}
        </section>
      )}
    </div>
  )
}
