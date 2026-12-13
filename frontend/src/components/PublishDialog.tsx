import {
  InlineNotification,
  Modal,
  StructuredListBody,
  StructuredListCell,
  StructuredListHead,
  StructuredListRow,
  StructuredListWrapper,
  Tag,
  TextInput,
} from '@carbon/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, ApiError } from '../api'
import { usageText } from './ElementActions'

type Props = {
  open: boolean
  onClose: () => void
  onResult: (kind: 'success' | 'error', text: string) => void
  onChange: () => void
}

const TAG = { added: 'green', changed: 'blue', removed: 'red' } as const

export default function PublishDialog({ open, onClose, onResult, onChange }: Props) {
  const qc = useQueryClient()
  const [note, setNote] = useState('')
  const preview = useQuery({ queryKey: ['preview'], queryFn: api.previewPublish, enabled: open, staleTime: 0 })

  const finish = (text: string) => {
    onClose()
    onResult('success', text)
    onChange()
  }
  const fail = (e: unknown) => onResult('error', e instanceof ApiError ? e.message : String(e))

  const publish = useMutation({
    mutationFn: () => api.publish(note),
    onSuccess: (r) => {
      setNote('')
      qc.invalidateQueries({ queryKey: ['versions'] })
      finish(`Published version ${r.version}`)
    },
    onError: fail,
  })
  const discard = useMutation({
    mutationFn: api.discardDraft,
    onSuccess: () => finish('Draft discarded'),
    onError: fail,
  })

  const data = preview.data
  const blocked = !data?.has_draft || data.changes.length === 0 || data.blockers.length > 0

  return (
    <Modal
      size="lg"
      open={open}
      modalHeading="Review and publish"
      primaryButtonText="Publish"
      secondaryButtonText="Discard draft"
      primaryButtonDisabled={blocked}
      onRequestClose={onClose}
      onRequestSubmit={() => publish.mutate()}
      onSecondarySubmit={() => discard.mutate()}
    >
      <div className="stack">
        {!data && <p>Checking the impact on existing data…</p>}
        {data && !data.has_draft && <p>There is no draft to publish.</p>}
        {data?.blockers.map((b) => (
          <InlineNotification key={b} kind="error" lowContrast hideCloseButton title="Publishing is blocked" subtitle={b} />
        ))}
        {data && data.has_draft && data.changes.length === 0 && <p>The draft has no changes compared to the published version.</p>}
        {data && data.has_draft && (
          <TextInput
            id="publish-note"
            labelText="Note for the history (optional)"
            placeholder="Why this version?"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        )}
        {data && data.changes.length > 0 && (
          <StructuredListWrapper isCondensed aria-label="Changes">
            <StructuredListHead>
              <StructuredListRow head>
                <StructuredListCell head>Change</StructuredListCell>
                <StructuredListCell head>Element</StructuredListCell>
                <StructuredListCell head>What</StructuredListCell>
                <StructuredListCell head>Impact on data</StructuredListCell>
              </StructuredListRow>
            </StructuredListHead>
            <StructuredListBody>
              {data.changes.map((c) => (
                <StructuredListRow key={c.uri}>
                  <StructuredListCell>
                    <Tag type={TAG[c.change]}>{c.change}</Tag>
                  </StructuredListCell>
                  <StructuredListCell>
                    {c.kind}: {c.label}
                    {c.owner ? ` (${c.owner})` : ''}
                  </StructuredListCell>
                  <StructuredListCell>{c.details.join('; ') || '—'}</StructuredListCell>
                  <StructuredListCell>
                    {c.change === 'added' ? '—' : usageText({ instances: 0, values: 0, links: 0, ...c.usage })}
                  </StructuredListCell>
                </StructuredListRow>
              ))}
            </StructuredListBody>
          </StructuredListWrapper>
        )}
      </div>
    </Modal>
  )
}
