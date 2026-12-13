import { Button, Checkbox, InlineNotification, Modal, Select, SelectItem, TextInput } from '@carbon/react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import {
  api,
  ApiError,
  DATATYPES,
  type ActionCriterion,
  type ActionDefinition,
  type ActionRule,
  type ActionType,
  type AttributeInfo,
  type ClassDescription,
  type RelationInfo,
  type ValueSource,
} from '../api'

// -- editor state ------------------------------------------------------------------------------
// Ids (p1, r2...) are generated and never shown: people pick parameters and earlier steps by name.

type SetRow = { attr: string; from: 'param' | 'value'; param: string; value: string }
type Param = { id: string; label: string; kind: 'value' | 'instance'; datatype: string; cls: string; required: boolean }
type Rule = {
  type: ActionRule['type']
  id: string
  cls: string
  target: string // "p:<id>" or "r:<id>"
  source: string
  relation: string
  direction: 'out' | 'in'
  mode: 'copy' | 'move'
  set: SetRow[]
}
type Criterion = { param: string; attribute: string; operator: string; value: string; message: string }

const RULE_LABELS: Record<ActionRule['type'], string> = {
  create_instance: 'Create an instance',
  update_instance: 'Change an instance',
  delete_instance: 'Delete an instance',
  create_link: 'Create a link',
  delete_link: 'Delete a link',
  copy_links: 'Copy or move links to another instance',
}
const OPERATORS: [string, string][] = [
  ['eq', 'is'],
  ['ne', 'is not'],
  ['gt', 'is greater than'],
  ['ge', 'is at least'],
  ['lt', 'is less than'],
  ['le', 'is at most'],
  ['empty', 'is empty'],
  ['not_empty', 'is not empty'],
]

const refOf = (s: string) => (s.startsWith('p:') ? { param: s.slice(2) } : { rule: s.slice(2) })
const refString = (r: { param: string } | { rule: string }) => ('param' in r ? `p:${r.param}` : `r:${r.rule}`)

function fromDefinition(d: ActionDefinition): { params: Param[]; rules: Rule[]; criteria: Criterion[] } {
  const row = (set: Record<string, ValueSource>): SetRow[] =>
    Object.entries(set).map(([attr, src]) =>
      'param' in src
        ? { attr, from: 'param', param: src.param, value: '' }
        : { attr, from: 'value', param: '', value: src.value },
    )
  return {
    params: d.parameters.map((p) => ({
      id: p.id, label: p.label, kind: p.kind, datatype: p.datatype ?? 'string', cls: p.class ?? '', required: p.required,
    })),
    rules: d.rules.map((r) => ({
      type: r.type,
      id: 'id' in r ? r.id : '',
      cls: 'class' in r ? r.class : '',
      target: 'target' in r ? refString(r.target) : 'to' in r ? refString(r.to) : '',
      source: 'source' in r ? refString(r.source) : 'from' in r ? refString(r.from) : '',
      relation: 'relation' in r ? r.relation : '',
      direction: 'direction' in r ? r.direction : 'out',
      mode: 'mode' in r ? r.mode : 'move',
      set: 'set' in r ? row(r.set) : [],
    })),
    criteria: d.criteria.map((c) => ({
      param: c.param, attribute: c.attribute ?? '', operator: c.operator, value: c.value ?? '', message: c.message,
    })),
  }
}

function toDefinition(params: Param[], rules: Rule[], criteria: Criterion[]): ActionDefinition {
  const set = (rows: SetRow[]): Record<string, ValueSource> =>
    Object.fromEntries(rows.filter((r) => r.attr).map((r) => [r.attr, r.from === 'param' ? { param: r.param } : { value: r.value }]))
  return {
    parameters: params.map((p) => ({
      id: p.id,
      label: p.label,
      kind: p.kind,
      required: p.required,
      ...(p.kind === 'value' ? { datatype: p.datatype } : { class: p.cls }),
    })),
    criteria: criteria.map((c) => ({
      param: c.param,
      operator: c.operator,
      message: c.message,
      ...(c.attribute ? { attribute: c.attribute } : {}),
      ...(c.operator !== 'empty' && c.operator !== 'not_empty' ? { value: c.value } : {}),
    })) as ActionCriterion[],
    rules: rules.map((r): ActionRule => {
      switch (r.type) {
        case 'create_instance':
          return { type: r.type, id: r.id, class: r.cls, set: set(r.set) }
        case 'update_instance':
          return { type: r.type, target: refOf(r.target), set: set(r.set) }
        case 'delete_instance':
          return { type: r.type, target: refOf(r.target) }
        case 'copy_links':
          return { type: r.type, relation: r.relation, direction: r.direction, mode: r.mode, from: refOf(r.source), to: refOf(r.target) }
        default:
          return { type: r.type, relation: r.relation, source: refOf(r.source), target: refOf(r.target) }
      }
    }),
  }
}

// -- component ------------------------------------------------------------------------------------

type Props = {
  open: boolean
  existing: ActionType | null
  classes: ClassDescription[]
  onClose: () => void
  onSaved: () => void
}

export default function ActionEditor({ open, existing, classes, onClose, onSaved }: Props) {
  const qc = useQueryClient()
  const initial = useMemo(
    () => (existing ? fromDefinition(existing.definition) : { params: [], rules: [], criteria: [] }),
    [existing],
  )
  const [label, setLabel] = useState(existing?.label ?? '')
  const [description, setDescription] = useState(existing?.description ?? '')
  const [role, setRole] = useState<ActionType['required_role']>(existing?.required_role ?? 'data-editor')
  const [params, setParams] = useState<Param[]>(initial.params)
  const [rules, setRules] = useState<Rule[]>(initial.rules)
  const [criteria, setCriteria] = useState<Criterion[]>(initial.criteria)
  const [errors, setErrors] = useState<string[]>([])
  const [counter, setCounter] = useState(100)
  const nextId = (prefix: string) => {
    setCounter(counter + 1)
    return `${prefix}${counter}`
  }

  const byUri = useMemo(() => new Map(classes.map((c) => [c.uri, c])), [classes])
  const usable = classes.filter((c) => !c.deprecated)
  const chain = (uri: string): ClassDescription[] => {
    const out: ClassDescription[] = []
    for (let c = byUri.get(uri); c; c = c.parent ? byUri.get(c.parent) : undefined) out.unshift(c)
    return out
  }
  const attrsOf = (uri: string): AttributeInfo[] => chain(uri).flatMap((c) => c.attributes).filter((a) => !a.deprecated)
  const relsOf = (uri: string): RelationInfo[] => chain(uri).flatMap((c) => c.relations).filter((r) => !r.deprecated)
  const isSub = (cls: string, ancestor: string) => chain(cls).some((c) => c.uri === ancestor)
  const name = (uri: string) => byUri.get(uri)?.label ?? '?'

  /** Instances a step can refer to: instance parameters, and instances created by earlier steps. */
  const refsBefore = (index: number): { key: string; text: string; cls: string }[] => [
    ...params.filter((p) => p.kind === 'instance' && p.cls).map((p) => ({ key: `p:${p.id}`, text: p.label || '(unnamed)', cls: p.cls })),
    ...rules.slice(0, index).filter((r) => r.type === 'create_instance' && r.cls).map((r) => ({
      key: `r:${r.id}`, text: `New ${name(r.cls)} (step ${rules.indexOf(r) + 1})`, cls: r.cls,
    })),
  ]
  const refClass = (key: string, index: number) => refsBefore(index).find((r) => r.key === key)?.cls ?? ''

  const save = useMutation({
    mutationFn: async () => {
      const definition = toDefinition(params, rules, criteria)
      if (existing) await api.updateAction(existing.uri, { label, description, required_role: role, definition })
      else await api.createAction({ label, description, required_role: role, definition })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['actions'] })
      onSaved()
    },
    onError: (e) => setErrors(e instanceof ApiError ? [e.message] : [String(e)]),
  })

  const patch = <T,>(list: T[], set: (l: T[]) => void, i: number, change: Partial<T>) =>
    set(list.map((x, j) => (j === i ? { ...x, ...change } : x)))
  const remove = <T,>(list: T[], set: (l: T[]) => void, i: number) => set(list.filter((_, j) => j !== i))

  const sourceRow = (rule: Rule, i: number, row: SetRow, k: number) => {
    const attr = attrsOf(rule.type === 'create_instance' ? rule.cls : refClass(rule.target, i)).find((a) => a.uri === row.attr)
    const compatible = params.filter((p) => p.kind === 'value' && (!attr || p.datatype === attr.datatype))
    const setRow = (change: Partial<SetRow>) =>
      patch(rules, setRules, i, { set: rule.set.map((x, j) => (j === k ? { ...x, ...change } : x)) })
    return (
      <div className="row" key={k}>
        <Select id={`set-attr-${i}-${k}`} labelText="Attribute" size="sm" value={row.attr} onChange={(e) => setRow({ attr: e.target.value })}>
          <SelectItem value="" text="Choose" />
          {attrsOf(rule.type === 'create_instance' ? rule.cls : refClass(rule.target, i)).map((a) => (
            <SelectItem key={a.uri} value={a.uri} text={`${a.label} (${a.datatype})`} />
          ))}
        </Select>
        <Select id={`set-from-${i}-${k}`} labelText="Gets" size="sm" value={row.from} onChange={(e) => setRow({ from: e.target.value as SetRow['from'] })}>
          <SelectItem value="param" text="the parameter" />
          <SelectItem value="value" text="a fixed value" />
        </Select>
        {row.from === 'param' ? (
          <Select id={`set-param-${i}-${k}`} labelText="Parameter" size="sm" value={row.param} onChange={(e) => setRow({ param: e.target.value })}>
            <SelectItem value="" text="Choose" />
            {compatible.map((p) => (
              <SelectItem key={p.id} value={p.id} text={p.label || '(unnamed)'} />
            ))}
          </Select>
        ) : (
          <TextInput id={`set-value-${i}-${k}`} labelText="Value" size="sm" value={row.value} onChange={(e) => setRow({ value: e.target.value })} />
        )}
        <Button size="sm" kind="danger--ghost" onClick={() => patch(rules, setRules, i, { set: rule.set.filter((_, j) => j !== k) })}>
          Remove
        </Button>
      </div>
    )
  }

  const refSelect = (id: string, text: string, value: string, i: number, onChange: (v: string) => void, accept?: (cls: string) => boolean) => (
    <Select id={id} labelText={text} size="sm" value={value} onChange={(e) => onChange(e.target.value)}>
      <SelectItem value="" text="Choose" />
      {refsBefore(i).filter((r) => !accept || accept(r.cls)).map((r) => (
        <SelectItem key={r.key} value={r.key} text={r.text} />
      ))}
    </Select>
  )

  const ruleBody = (rule: Rule, i: number) => {
    const setEditor = (cls: string) => (
      <>
        {rule.set.map((row, k) => sourceRow(rule, i, row, k))}
        <Button size="sm" kind="ghost" disabled={!cls} onClick={() => patch(rules, setRules, i, { set: [...rule.set, { attr: '', from: 'param', param: '', value: '' }] })}>
          Add a value to set
        </Button>
      </>
    )
    switch (rule.type) {
      case 'create_instance':
        return (
          <>
            <Select id={`rule-class-${i}`} labelText="Class" size="sm" value={rule.cls} onChange={(e) => patch(rules, setRules, i, { cls: e.target.value, set: [] })}>
              <SelectItem value="" text="Choose" />
              {usable.map((c) => (
                <SelectItem key={c.uri} value={c.uri} text={c.label} />
              ))}
            </Select>
            {setEditor(rule.cls)}
          </>
        )
      case 'update_instance':
        return (
          <>
            {refSelect(`rule-target-${i}`, 'Instance', rule.target, i, (v) => patch(rules, setRules, i, { target: v, set: [] }))}
            {setEditor(refClass(rule.target, i))}
          </>
        )
      case 'delete_instance':
        return refSelect(`rule-target-${i}`, 'Instance (its links are deleted too)', rule.target, i, (v) => patch(rules, setRules, i, { target: v }))
      case 'copy_links': {
        const fromClass = refClass(rule.source, i)
        const all = classes.flatMap((c) => c.relations).filter((r) => !r.deprecated)
        const choices = rule.direction === 'out' ? relsOf(fromClass) : all.filter((r) => isSub(fromClass, r.range))
        const rel = choices.find((r) => r.uri === rule.relation)
        const sameKind = (cls: string) => !rel || (rule.direction === 'out' ? relsOf(cls).some((r) => r.uri === rel.uri) : isSub(cls, rel.range))
        return (
          <>
            <Select id={`rule-mode-${i}`} labelText="Do" size="sm" value={rule.mode} onChange={(e) => patch(rules, setRules, i, { mode: e.target.value as Rule['mode'] })}>
              <SelectItem value="move" text="Move (the first instance loses them)" />
              <SelectItem value="copy" text="Copy (both have them)" />
            </Select>
            <Select id={`rule-direction-${i}`} labelText="Which links" size="sm" value={rule.direction} onChange={(e) => patch(rules, setRules, i, { direction: e.target.value as Rule['direction'], relation: '', target: '' })}>
              <SelectItem value="out" text="Links that start from the instance" />
              <SelectItem value="in" text="Links that point to the instance" />
            </Select>
            {refSelect(`rule-source-${i}`, 'From instance', rule.source, i, (v) => patch(rules, setRules, i, { source: v, relation: '', target: '' }))}
            <Select id={`rule-relation-${i}`} labelText="Relation" size="sm" value={rule.relation} onChange={(e) => patch(rules, setRules, i, { relation: e.target.value, target: '' })}>
              <SelectItem value="" text="Choose" />
              {choices.map((r) => (
                <SelectItem key={r.uri} value={r.uri} text={`${r.label} → ${name(r.range)}`} />
              ))}
            </Select>
            {refSelect(`rule-target-${i}`, 'To instance', rule.target, i, (v) => patch(rules, setRules, i, { target: v }), sameKind)}
          </>
        )
      }
      default: {
        const srcClass = refClass(rule.source, i)
        const rel = relsOf(srcClass).find((r) => r.uri === rule.relation)
        return (
          <>
            {refSelect(`rule-source-${i}`, 'From', rule.source, i, (v) => patch(rules, setRules, i, { source: v, relation: '', target: '' }))}
            <Select id={`rule-relation-${i}`} labelText="Relation" size="sm" value={rule.relation} onChange={(e) => patch(rules, setRules, i, { relation: e.target.value, target: '' })}>
              <SelectItem value="" text="Choose" />
              {relsOf(srcClass).map((r) => (
                <SelectItem key={r.uri} value={r.uri} text={`${r.label} → ${name(r.range)}`} />
              ))}
            </Select>
            {refSelect(`rule-target-${i}`, 'To', rule.target, i, (v) => patch(rules, setRules, i, { target: v }), (cls) => !rel || isSub(cls, rel.range))}
          </>
        )
      }
    }
  }

  const criterionRow = (c: Criterion, i: number) => {
    const p = params.find((x) => x.id === c.param)
    const upd = (change: Partial<Criterion>) => patch(criteria, setCriteria, i, change)
    return (
      <div key={i} className="stack">
        <div className="row">
          <Select id={`crit-param-${i}`} labelText="When" size="sm" value={c.param} onChange={(e) => upd({ param: e.target.value, attribute: '' })}>
            <SelectItem value="" text="Choose a parameter" />
            {params.map((x) => (
              <SelectItem key={x.id} value={x.id} text={x.label || '(unnamed)'} />
            ))}
          </Select>
          {p?.kind === 'instance' && (
            <Select id={`crit-attr-${i}`} labelText="its" size="sm" value={c.attribute} onChange={(e) => upd({ attribute: e.target.value })}>
              <SelectItem value="" text="Choose an attribute" />
              {attrsOf(p.cls).map((a) => (
                <SelectItem key={a.uri} value={a.uri} text={a.label} />
              ))}
            </Select>
          )}
          <Select id={`crit-op-${i}`} labelText="must be" size="sm" value={c.operator} onChange={(e) => upd({ operator: e.target.value })}>
            {OPERATORS.map(([v, t]) => (
              <SelectItem key={v} value={v} text={t} />
            ))}
          </Select>
          {c.operator !== 'empty' && c.operator !== 'not_empty' && (
            <TextInput id={`crit-value-${i}`} labelText="Value" size="sm" value={c.value} onChange={(e) => upd({ value: e.target.value })} />
          )}
        </div>
        <div className="row">
          <TextInput id={`crit-msg-${i}`} labelText="Message if not satisfied" size="sm" value={c.message} onChange={(e) => upd({ message: e.target.value })} />
          <Button size="sm" kind="danger--ghost" onClick={() => remove(criteria, setCriteria, i)}>
            Remove condition
          </Button>
        </div>
      </div>
    )
  }

  return (
    <Modal
      size="lg"
      open={open}
      modalHeading={existing ? `Edit action type "${existing.label}"` : 'New action type'}
      primaryButtonText="Save to draft"
      secondaryButtonText="Cancel"
      onRequestClose={onClose}
      onRequestSubmit={() => {
        setErrors([])
        save.mutate()
      }}
    >
      <div className="stack">
        {errors.map((t, i) => (
          <InlineNotification key={i} kind="error" title={t} hideCloseButton lowContrast />
        ))}
        <TextInput id="action-label" labelText="Name" value={label} onChange={(e) => setLabel(e.target.value)} />
        <TextInput id="action-desc" labelText="Description" value={description} onChange={(e) => setDescription(e.target.value)} />
        <Select id="action-role" labelText="Who can run it" value={role} onChange={(e) => setRole(e.target.value as typeof role)}>
          <SelectItem value="data-editor" text="Data editors and ontology admins" />
          <SelectItem value="ontology-admin" text="Ontology admins only" />
        </Select>

        <h5>1. Parameters (what the user fills in)</h5>
        {params.map((p, i) => (
          <div className="row" key={p.id}>
            <TextInput id={`param-label-${i}`} labelText="Label" size="sm" value={p.label} onChange={(e) => patch(params, setParams, i, { label: e.target.value })} />
            <Select id={`param-kind-${i}`} labelText="Kind" size="sm" value={p.kind} onChange={(e) => patch(params, setParams, i, { kind: e.target.value as Param['kind'] })}>
              <SelectItem value="value" text="A value" />
              <SelectItem value="instance" text="An existing instance" />
            </Select>
            {p.kind === 'value' ? (
              <Select id={`param-type-${i}`} labelText="Type" size="sm" value={p.datatype} onChange={(e) => patch(params, setParams, i, { datatype: e.target.value })}>
                {DATATYPES.map((d) => (
                  <SelectItem key={d} value={d} text={d} />
                ))}
              </Select>
            ) : (
              <Select id={`param-class-${i}`} labelText="Class" size="sm" value={p.cls} onChange={(e) => patch(params, setParams, i, { cls: e.target.value })}>
                <SelectItem value="" text="Choose" />
                {usable.map((c) => (
                  <SelectItem key={c.uri} value={c.uri} text={c.label} />
                ))}
              </Select>
            )}
            <Checkbox id={`param-req-${i}`} labelText="Required" checked={p.required} onChange={(_, { checked }) => patch(params, setParams, i, { required: checked })} />
            <Button size="sm" kind="danger--ghost" onClick={() => remove(params, setParams, i)}>
              Remove
            </Button>
          </div>
        ))}
        <Button size="sm" kind="tertiary" onClick={() => setParams([...params, { id: nextId('p'), label: '', kind: 'value', datatype: 'string', cls: '', required: true }])}>
          Add parameter
        </Button>

        <h5>2. Conditions (checked before anything changes)</h5>
        {criteria.map(criterionRow)}
        <Button size="sm" kind="tertiary" disabled={params.length === 0} onClick={() => setCriteria([...criteria, { param: '', attribute: '', operator: 'eq', value: '', message: '' }])}>
          Add condition
        </Button>

        <h5>3. Steps (applied in order, all or nothing)</h5>
        {rules.map((r, i) => (
          <div key={i} className="stack" style={{ borderLeft: '3px solid #0f62fe', paddingLeft: '1rem' }}>
            <strong>
              Step {i + 1}: {RULE_LABELS[r.type]}
            </strong>
            {ruleBody(r, i)}
            <Button size="sm" kind="danger--ghost" onClick={() => remove(rules, setRules, i)}>
              Remove step
            </Button>
          </div>
        ))}
        <div className="row">
          {(Object.keys(RULE_LABELS) as ActionRule['type'][]).map((t) => (
            <Button
              key={t}
              size="sm"
              kind="tertiary"
              onClick={() => setRules([...rules, { type: t, id: nextId('r'), cls: '', target: '', source: '', relation: '', direction: 'out', mode: 'move', set: [] }])}
            >
              + {RULE_LABELS[t]}
            </Button>
          ))}
        </div>
      </div>
    </Modal>
  )
}
