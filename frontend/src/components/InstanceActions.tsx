import { useAuth } from '../auth'
import {
  Button,
  InlineNotification,
  Modal,
  StructuredListBody,
  StructuredListCell,
  StructuredListRow,
  StructuredListWrapper,
  TextInput,
} from '@carbon/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, ApiError, type AttributeInfo, type HistoryEvent, type Instance } from '../api'
import { instanceLabel } from './InstanceRelations'

type Props = {
  instance: Instance
  attributes: AttributeInfo[]
  onDeleted: () => void
}

type Mode = 'edit' | 'delete' | 'history' | null

function inputType(a: AttributeInfo) {
  if (a.datatype === 'integer' || a.datatype === 'decimal') return 'number'
  if (a.datatype === 'date') return 'date'
  return 'text'
}

export function describeEvent(e: HistoryEvent, attrs: AttributeInfo[]): string {
  const name = (uri: string) => attrs.find((a) => a.uri === uri)?.label ?? uri.slice(-8)
  const d = e.detail as Record<string, any>
  switch (e.action) {
    case 'create':
      return 'Created'
    case 'update':
      return (
        'Changed ' +
        Object.entries(d.changes as Record<string, unknown[]>)
          .map(([k, [from, to]]) => `${name(k)}: ${from ?? '—'} → ${to ?? '—'}`)
          .join('; ')
      )
    case 'delete':
      return 'Deleted'
    case 'link':
      return 'Linked'
    case 'unlink':
      return 'Unlinked'
    case 'action':
      return `Action: ${d.label}`
  }
}

export default function InstanceActions({ instance, attributes, onDeleted }: Props) {
  const qc = useQueryClient()
  const [mode, setMode] = useState<Mode>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [errors, setErrors] = useState<string[]>([])
  const [warnings, setWarnings] = useState<string[]>([])

  const editable = attributes.filter((a) => !a.deprecated)
  const open = (m: Mode) => {
    setValues(Object.fromEntries(editable.map((a) => [a.uri, String(instance.values[a.uri] ?? '')])))
    setErrors([])
    setWarnings([])
    setMode(m)
  }
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['instances'] })
    qc.invalidateQueries({ queryKey: ['instance-relations'] })
    qc.invalidateQueries({ queryKey: ['history'] })
  }

  const impact = useQuery({
    queryKey: ['impact', instance.uri],
    queryFn: () => api.instanceImpact(instance.uri),
    enabled: mode === 'delete',
  })
  const history = useQuery({
    queryKey: ['history', instance.uri],
    queryFn: () => api.history(instance.uri),
    enabled: mode === 'history',
  })

  const save = useMutation({
    mutationFn: () => {
      // Send only what changed; an emptied field clears the value.
      const changed: Record<string, unknown> = {}
      for (const a of editable) {
        const before = String(instance.values[a.uri] ?? '')
        const now = values[a.uri] ?? ''
        if (now !== before) changed[a.uri] = now === '' ? null : now
      }
      return api.updateInstance(instance.uri, changed)
    },
    onSuccess: (r) => {
      refresh()
      if (r.warnings.length) setWarnings(r.warnings)
      else setMode(null)
    },
    onError: (e) => setErrors(e instanceof ApiError ? e.violations : [String(e)]),
  })

  const remove = useMutation({
    mutationFn: () => api.deleteInstance(instance.uri),
    onSuccess: () => {
      refresh()
      setMode(null)
      onDeleted()
    },
    onError: (e) => setErrors(e instanceof ApiError ? e.violations : [String(e)]),
  })

  const links = (impact.data?.outgoing ?? 0) + (impact.data?.incoming ?? 0)

  const { me } = useAuth()
  if (!me.can_edit_data) return null
  return (
    <>
      <div className="row">
        <Button size="sm" kind="tertiary" onClick={() => open('edit')}>
          Edit
        </Button>
        <Button size="sm" kind="ghost" onClick={() => open('history')}>
          History
        </Button>
        <Button size="sm" kind="danger--ghost" onClick={() => open('delete')}>
          Delete
        </Button>
      </div>

      <Modal
        open={mode === 'edit'}
        modalHeading={`Edit ${instanceLabel(instance)}`}
        primaryButtonText={warnings.length ? 'Close' : 'Save'}
        secondaryButtonText="Cancel"
        onRequestClose={() => setMode(null)}
        onRequestSubmit={() => (warnings.length ? setMode(null) : save.mutate())}
      >
        <div className="stack">
          {errors.map((t, i) => (
            <InlineNotification key={i} kind="error" title={t} hideCloseButton lowContrast />
          ))}
          {warnings.map((t, i) => (
            <InlineNotification key={`w${i}`} kind="warning" title={`Saved. ${t}`} hideCloseButton lowContrast />
          ))}
          {editable.map((a) => (
            <TextInput
              key={a.uri}
              id={`edit-${a.uri}`}
              type={inputType(a)}
              labelText={`${a.label} (${a.datatype})${a.required ? ' *' : ''}`}
              value={values[a.uri] ?? ''}
              onChange={(e) => setValues({ ...values, [a.uri]: e.target.value })}
            />
          ))}
        </div>
      </Modal>

      <Modal
        danger
        open={mode === 'delete'}
        modalHeading={`Delete ${instanceLabel(instance)}?`}
        primaryButtonText="Delete"
        secondaryButtonText="Cancel"
        primaryButtonDisabled={!impact.data}
        onRequestClose={() => setMode(null)}
        onRequestSubmit={() => remove.mutate()}
      >
        <div className="stack">
          {errors.map((t, i) => (
            <InlineNotification key={i} kind="error" title={t} hideCloseButton lowContrast />
          ))}
          <p>
            {impact.data
              ? links
                ? `This also removes ${impact.data.outgoing} outgoing and ${impact.data.incoming} incoming link(s).`
                : 'It has no links.'
              : 'Checking links…'}
          </p>
          <p>The change is recorded in the history.</p>
        </div>
      </Modal>

      <Modal
        passiveModal
        open={mode === 'history'}
        modalHeading={`History of ${instanceLabel(instance)}`}
        onRequestClose={() => setMode(null)}
      >
        {(history.data ?? []).length === 0 ? (
          <p>No events.</p>
        ) : (
          <StructuredListWrapper isCondensed aria-label="History">
            <StructuredListBody>
              {history.data!.map((e, i) => (
                <StructuredListRow key={i}>
                  <StructuredListCell>{new Date(e.at).toLocaleString()}</StructuredListCell>
                  <StructuredListCell>{e.actor}</StructuredListCell>
                  <StructuredListCell>{describeEvent(e, attributes)}</StructuredListCell>
                </StructuredListRow>
              ))}
            </StructuredListBody>
          </StructuredListWrapper>
        )}
      </Modal>
    </>
  )
}
