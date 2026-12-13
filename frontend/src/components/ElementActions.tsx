import { useAuth } from '../auth'
import { Button, Checkbox, InlineNotification, Modal, Select, SelectItem, TextInput } from '@carbon/react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, ApiError, DATATYPES, type Usage } from '../api'

export type EditableElement = {
  uri: string
  kind: 'class' | 'attribute' | 'relation'
  label: string
  deprecated: boolean
  required?: boolean
  identifier?: boolean
  datatype?: string
  single?: boolean
  inverse_label?: string | null
}

type Props = {
  element: EditableElement
  onResult: (kind: 'success' | 'error', text: string) => void
  onChange: () => void
}

type Mode = 'edit' | 'deprecate' | 'delete' | null

export function usageText(u: Pick<Usage, 'instances' | 'values' | 'links'> & { actions?: string[] }): string {
  const parts = []
  if (u.instances) parts.push(`${u.instances} instance(s)`)
  if (u.values) parts.push(`${u.values} stored value(s)`)
  if (u.links) parts.push(`${u.links} link(s)`)
  if (u.actions?.length) parts.push(`action type(s) ${u.actions.join(', ')}`)
  return parts.length ? `Used by ${parts.join(', ')}.` : 'Not used by any data.'
}

export default function ElementActions({ element, onResult, onChange }: Props) {
  const [mode, setMode] = useState<Mode>(null)
  const [label, setLabel] = useState(element.label)
  const [required, setRequired] = useState(element.required ?? false)
  const [identifier, setIdentifier] = useState(element.identifier ?? false)
  const [datatype, setDatatype] = useState(element.datatype ?? 'string')
  const [single, setSingle] = useState(element.single ?? false)
  const [inverse, setInverse] = useState(element.inverse_label ?? '')

  const usage = useQuery({
    queryKey: ['usage', element.uri, mode],
    queryFn: () => api.usage(element.uri),
    enabled: mode !== null,
    staleTime: 0,
  })

  const done = (text: string) => {
    setMode(null)
    onResult('success', text)
    onChange()
  }
  const fail = (e: unknown) => onResult('error', e instanceof ApiError ? e.message : String(e))

  const open = (m: Mode) => {
    setLabel(element.label)
    setRequired(element.required ?? false)
    setDatatype(element.datatype ?? 'string')
    setSingle(element.single ?? false)
    setInverse(element.inverse_label ?? '')
    setMode(m)
  }

  const edit = useMutation({
    mutationFn: () => {
      if (element.kind === 'class') return api.updateClass(element.uri, { label })
      if (element.kind === 'attribute') {
        return api.updateAttribute(element.uri, {
          label,
          required,
          ...(identifier !== (element.identifier ?? false) ? { identifier } : {}),
          ...(datatype !== element.datatype ? { datatype } : {}),
        })
      }
      return api.updateRelation(element.uri, {
        label,
        single,
        inverse_label: inverse.trim() || null,
      })
    },
    onSuccess: () => done(`'${label}' updated in the draft`),
    onError: fail,
  })
  const deprecate = useMutation({
    mutationFn: () => api.deprecate(element.uri, !element.deprecated),
    onSuccess: () => done(element.deprecated ? `'${element.label}' restored` : `'${element.label}' deprecated`),
    onError: fail,
  })
  const remove = useMutation({
    mutationFn: () => api.deleteElement(element.uri),
    onSuccess: () => done(`'${element.label}' deleted from the draft`),
    onError: fail,
  })

  const u = usage.data
  const typeLocked = !!u && u.values > 0

  const { me } = useAuth()
  if (!me.can_edit_ontology) return null
  return (
    <span className="actions">
      <Button kind="ghost" size="sm" onClick={() => open('edit')}>
        Edit
      </Button>
      <Button kind="ghost" size="sm" onClick={() => open('deprecate')}>
        {element.deprecated ? 'Restore' : 'Deprecate'}
      </Button>
      <Button kind="danger--ghost" size="sm" onClick={() => open('delete')}>
        Delete
      </Button>

      <Modal
        open={mode === 'edit'}
        modalHeading={`Edit ${element.kind}`}
        primaryButtonText="Save to draft"
        secondaryButtonText="Cancel"
        primaryButtonDisabled={!label.trim()}
        onRequestClose={() => setMode(null)}
        onRequestSubmit={() => edit.mutate()}
      >
        <div className="stack">
          <TextInput id={`edit-label-${element.uri}`} labelText="Label" value={label} onChange={(e) => setLabel(e.target.value)} />
          {u && <p>{usageText(u)}</p>}
          {element.kind === 'attribute' && (
            <>
              <Select
                id={`edit-type-${element.uri}`}
                labelText="Datatype"
                value={datatype}
                disabled={typeLocked}
                helperText={typeLocked ? 'Locked: values are stored. Deprecate it and create a new attribute.' : undefined}
                onChange={(e) => setDatatype(e.target.value)}
              >
                {DATATYPES.map((d) => (
                  <SelectItem key={d} value={d} text={d} />
                ))}
              </Select>
              <Checkbox
                id={`edit-required-${element.uri}`}
                labelText="Required (a missing value only warns)"
                checked={required}
                onChange={(_, { checked }) => setRequired(checked)}
              />
              <Checkbox
                id={`edit-identifier-${element.uri}`}
                labelText="Identifier: names the instances (lists, Excel links, action messages). One per class."
                checked={identifier}
                onChange={(_, { checked }) => setIdentifier(checked)}
              />
            </>
          )}
          {element.kind === 'relation' && (
            <>
              <TextInput
                id={`edit-inverse-${element.uri}`}
                labelText="Inverse label (empty removes it)"
                value={inverse}
                onChange={(e) => setInverse(e.target.value)}
              />
              <Checkbox
                id={`edit-single-${element.uri}`}
                labelText="At most one target per source"
                checked={single}
                onChange={(_, { checked }) => setSingle(checked)}
              />
            </>
          )}
        </div>
      </Modal>

      <Modal
        open={mode === 'deprecate'}
        modalHeading={element.deprecated ? `Restore '${element.label}'` : `Deprecate '${element.label}'`}
        primaryButtonText={element.deprecated ? 'Restore' : 'Deprecate'}
        secondaryButtonText="Cancel"
        onRequestClose={() => setMode(null)}
        onRequestSubmit={() => deprecate.mutate()}
      >
        <div className="stack">
          {u && <p>{usageText(u)}</p>}
          <p>
            {element.deprecated
              ? 'It will be available for new data again once you publish.'
              : 'Existing data stays readable, but nothing new can use it once you publish.'}
          </p>
        </div>
      </Modal>

      <Modal
        danger
        open={mode === 'delete'}
        modalHeading={`Delete '${element.label}'`}
        primaryButtonText="Delete from draft"
        secondaryButtonText="Cancel"
        primaryButtonDisabled={!u?.can_delete}
        onRequestClose={() => setMode(null)}
        onRequestSubmit={() => remove.mutate()}
      >
        <div className="stack">
          {u && <p>{usageText(u)}</p>}
          {u && !u.can_delete && (
            <InlineNotification
              kind="warning"
              lowContrast
              hideCloseButton
              title="It cannot be deleted"
              subtitle={`${u.blockers.join('; ')}. Deprecate it instead.`}
            />
          )}
          {u?.can_delete && <p>Nothing depends on it, so it can be removed safely.</p>}
        </div>
      </Modal>
    </span>
  )
}
