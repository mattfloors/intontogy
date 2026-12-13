import { Button, Checkbox, Select, SelectItem, TextInput } from '@carbon/react'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { api, ApiError, type ClassInfo, type RelationInfo } from '../api'
import AttributeForm from './AttributeForm'

type Props = {
  classUri: string
  classes: ClassInfo[]
  ownRelations: RelationInfo[]
  onResult: (kind: 'success' | 'error', text: string) => void
  onChange: () => void
}

export default function RelationEditor({ classUri, classes, ownRelations, onResult, onChange }: Props) {
  const [label, setLabel] = useState('')
  const [range, setRange] = useState('')
  const [single, setSingle] = useState(false)
  const [inverse, setInverse] = useState('')
  const [relation, setRelation] = useState('')

  const fail = (e: unknown) => onResult('error', e instanceof ApiError ? e.message : String(e))

  const add = useMutation({
    mutationFn: () => api.addRelation(classUri, label, range, single, inverse.trim() || null),
    onSuccess: () => {
      setLabel('')
      setInverse('')
      onResult('success', 'Relation added to the draft')
      onChange()
    },
    onError: fail,
  })
  const addAttr = useMutation({
    mutationFn: (v: { label: string; datatype: string; required: boolean }) =>
      api.addRelationAttribute(relation, v.label, v.datatype, v.required),
    onSuccess: () => {
      onResult('success', 'Relation attribute added to the draft')
      onChange()
    },
    onError: fail,
  })

  return (
    <>
      <section className="stack">
        <h4>New relation</h4>
        <TextInput id="rel-label" labelText="Label (e.g. feeds)" value={label} onChange={(e) => setLabel(e.target.value)} />
        <Select id="rel-range" labelText="Target class" value={range} onChange={(e) => setRange(e.target.value)}>
          <SelectItem value="" text="Choose a class" />
          {classes.map((c) => (
            <SelectItem key={c.uri} value={c.uri} text={c.label} />
          ))}
        </Select>
        <TextInput
          id="rel-inverse"
          labelText="Inverse label (optional, e.g. fed by)"
          value={inverse}
          onChange={(e) => setInverse(e.target.value)}
        />
        <Checkbox
          id="rel-single"
          labelText="At most one target per source"
          checked={single}
          onChange={(_, { checked }) => setSingle(checked)}
        />
        <Button disabled={!label.trim() || !range} onClick={() => add.mutate()}>
          Add relation
        </Button>
      </section>

      {ownRelations.length > 0 && (
        <section className="stack">
          <h4>Attribute on a relation</h4>
          <p>For data that belongs to the link itself, such as the date a pump was installed at a location.</p>
          <Select id="rel-attr-relation" labelText="Relation" value={relation} onChange={(e) => setRelation(e.target.value)}>
            <SelectItem value="" text="Choose a relation" />
            {ownRelations.map((r) => (
              <SelectItem key={r.uri} value={r.uri} text={r.label} />
            ))}
          </Select>
          {relation && (
            <AttributeForm
              idPrefix="rel-attr"
              submitLabel="Add relation attribute"
              onSubmit={(l, d, r) => addAttr.mutate({ label: l, datatype: d, required: r })}
            />
          )}
        </section>
      )}
    </>
  )
}
