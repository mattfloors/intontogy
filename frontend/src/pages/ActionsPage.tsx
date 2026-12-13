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
  TextInput,
} from '@carbon/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, ApiError, type ActionParam, type ActionResult, type ActionType } from '../api'
import ActionEditor from '../components/ActionEditor'
import { instanceLabel } from '../components/InstanceRelations'
import PublishDialog from '../components/PublishDialog'
import { useAuth } from '../auth'

// -- running an action --------------------------------------------------------------------------

function ParameterField({ param, value, onChange }: { param: ActionParam; value: string; onChange: (v: string) => void }) {
  const instances = useQuery({
    queryKey: ['instances', param.class],
    queryFn: () => api.instances(param.class!),
    enabled: param.kind === 'instance',
  })
  const label = `${param.label}${param.required ? ' *' : ''}`
  if (param.kind === 'instance')
    return (
      <Select id={`run-${param.id}`} labelText={label} value={value} onChange={(e) => onChange(e.target.value)}>
        <SelectItem value="" text="Choose an instance" />
        {(instances.data ?? []).map((i) => (
          <SelectItem key={i.uri} value={i.uri} text={instanceLabel(i)} />
        ))}
      </Select>
    )
  if (param.datatype === 'boolean')
    return (
      <Select id={`run-${param.id}`} labelText={label} value={value} onChange={(e) => onChange(e.target.value)}>
        <SelectItem value="" text="" />
        <SelectItem value="true" text="Yes" />
        <SelectItem value="false" text="No" />
      </Select>
    )
  const type = param.datatype === 'integer' || param.datatype === 'decimal' ? 'number' : param.datatype === 'date' ? 'date' : 'text'
  return <TextInput id={`run-${param.id}`} type={type} labelText={`${label} (${param.datatype})`} value={value} onChange={(e) => onChange(e.target.value)} />
}

function Runner({ action }: { action: ActionType }) {
  const qc = useQueryClient()
  const [values, setValues] = useState<Record<string, string>>({})
  const [result, setResult] = useState<ActionResult | null>(null)
  const [errors, setErrors] = useState<string[]>([])

  const run = useMutation({
    mutationFn: (commit: boolean) =>
      api.runAction(action.uri, Object.fromEntries(Object.entries(values).filter(([, v]) => v !== '')), commit),
    onSuccess: (r) => {
      setErrors([])
      setResult(r)
      if (r.committed) {
        setValues({})
        for (const key of ['instances', 'instance-relations', 'history']) qc.invalidateQueries({ queryKey: [key] })
      }
    },
    onError: (e) => {
      setResult(null)
      setErrors(e instanceof ApiError ? e.violations : [String(e)])
    },
  })

  return (
    <section className="stack">
      {action.description && <p>{action.description}</p>}
      {action.definition.parameters.map((p) => (
        <ParameterField key={p.id} param={p} value={values[p.id] ?? ''} onChange={(v) => setValues({ ...values, [p.id]: v })} />
      ))}
      <div className="row">
        <Button kind="secondary" disabled={run.isPending} onClick={() => run.mutate(false)}>
          Preview
        </Button>
        <Button disabled={run.isPending} onClick={() => run.mutate(true)}>
          Run
        </Button>
      </div>
      {errors.map((t, i) => (
        <InlineNotification key={i} kind="error" title={t} hideCloseButton lowContrast />
      ))}
      {result && (
        <div className="stack">
          <InlineNotification
            kind={result.committed ? 'success' : 'info'}
            hideCloseButton
            lowContrast
            title={result.committed ? 'Done' : 'Preview only: nothing was changed'}
          />
          <ul>
            {result.effects.map((e, i) => (
              <li key={i}>{e}</li>
            ))}
          </ul>
          {result.warnings.map((w, i) => (
            <InlineNotification key={i} kind="warning" title={w} hideCloseButton lowContrast />
          ))}
        </div>
      )}
    </section>
  )
}

// -- page ---------------------------------------------------------------------------------------------

export default function ActionsPage() {
  const qc = useQueryClient()
  const { me } = useAuth()
  const [chosen, setChosen] = useState('')
  const [editing, setEditing] = useState<{ action: ActionType | null; n: number } | null>(null)
  const [reviewing, setReviewing] = useState(false)
  const [message, setMessage] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)

  const published = useQuery({ queryKey: ['actions', 'published'], queryFn: () => api.listActions(false) })
  const drafts = useQuery({ queryKey: ['actions', 'draft'], queryFn: () => api.listActions(true), enabled: me.can_edit_ontology })
  const description = useQuery({ queryKey: ['describe'], queryFn: api.describe, enabled: me.can_edit_ontology })

  const canRun = (a: ActionType) => !a.deprecated && (a.required_role === 'data-editor' ? me.can_edit_data : me.can_edit_ontology)
  const runnable = (published.data ?? []).filter(canRun)
  const current = runnable.find((a) => a.uri === chosen)

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['actions'] })
    qc.invalidateQueries({ queryKey: ['classes'] })
    qc.invalidateQueries({ queryKey: ['describe'] })
  }
  const fail = (e: unknown) => setMessage({ kind: 'error', text: e instanceof ApiError ? e.message : String(e) })
  const remove = useMutation({ mutationFn: api.deleteAction, onSuccess: refresh, onError: fail })
  const retire = useMutation({
    mutationFn: (a: ActionType) => api.updateAction(a.uri, { deprecated: !a.deprecated }),
    onSuccess: refresh,
    onError: fail,
  })

  return (
    <div className="stack">
      <h1>Actions</h1>
      <p>An action is a guided change made of several steps that either all happen or none do.</p>
      {message && <InlineNotification kind={message.kind} title={message.text} onCloseButtonClick={() => setMessage(null)} />}

      <section className="stack">
        <h4>Run an action</h4>
        {runnable.length === 0 ? (
          <p>No published action is available to you yet.</p>
        ) : (
          <Select id="action-choose" labelText="Action" value={chosen} onChange={(e) => setChosen(e.target.value)}>
            <SelectItem value="" text="Choose an action" />
            {runnable.map((a) => (
              <SelectItem key={a.uri} value={a.uri} text={a.label} />
            ))}
          </Select>
        )}
        {current && <Runner key={current.uri} action={current} />}
      </section>

      {me.can_edit_ontology && (
        <section className="stack">
          <h4>Action types</h4>
          <p>Changes stay in the draft until you publish the ontology.</p>
          <div className="row">
            <Button size="sm" onClick={() => setEditing({ action: null, n: Date.now() })} disabled={!description.data}>
              New action type
            </Button>
            <Button size="sm" kind="secondary" onClick={() => setReviewing(true)}>
              Review and publish
            </Button>
          </div>
          {(drafts.data ?? []).length > 0 && (
            <StructuredListWrapper isCondensed aria-label="Action types">
              <StructuredListHead>
                <StructuredListRow head>
                  <StructuredListCell head>Name</StructuredListCell>
                  <StructuredListCell head>Who can run it</StructuredListCell>
                  <StructuredListCell head>Steps</StructuredListCell>
                  <StructuredListCell head> </StructuredListCell>
                </StructuredListRow>
              </StructuredListHead>
              <StructuredListBody>
                {drafts.data!.map((a) => (
                  <StructuredListRow key={a.uri}>
                    <StructuredListCell>
                      {a.label} {a.deprecated && <Tag type="gray">deprecated</Tag>}
                    </StructuredListCell>
                    <StructuredListCell>{a.required_role === 'ontology-admin' ? 'Ontology admins' : 'Data editors'}</StructuredListCell>
                    <StructuredListCell>{a.definition.rules.length}</StructuredListCell>
                    <StructuredListCell>
                      <Button size="sm" kind="tertiary" onClick={() => setEditing({ action: a, n: Date.now() })} disabled={!description.data}>
                        Edit
                      </Button>
                      <Button size="sm" kind="ghost" onClick={() => retire.mutate(a)}>
                        {a.deprecated ? 'Restore' : 'Deprecate'}
                      </Button>
                      <Button size="sm" kind="danger--ghost" onClick={() => remove.mutate(a.uri)}>
                        Delete
                      </Button>
                    </StructuredListCell>
                  </StructuredListRow>
                ))}
              </StructuredListBody>
            </StructuredListWrapper>
          )}
        </section>
      )}

      {editing && description.data && (
        <ActionEditor
          key={editing.n}
          open
          existing={editing.action}
          classes={description.data.classes}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            refresh()
          }}
        />
      )}
      <PublishDialog
        open={reviewing}
        onClose={() => setReviewing(false)}
        onResult={(kind, text) => setMessage({ kind, text })}
        onChange={refresh}
      />
    </div>
  )
}
