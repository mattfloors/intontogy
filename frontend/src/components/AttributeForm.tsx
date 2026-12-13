import { Button, Checkbox, Select, SelectItem, TextInput } from '@carbon/react'
import { useState } from 'react'
import { DATATYPES } from '../api'

type Props = {
  idPrefix: string
  submitLabel: string
  onSubmit: (label: string, datatype: string, required: boolean) => void
}

/** Label + datatype + required: shared by class attributes and relation attributes. */
export default function AttributeForm({ idPrefix, submitLabel, onSubmit }: Props) {
  const [label, setLabel] = useState('')
  const [datatype, setDatatype] = useState<string>('string')
  const [required, setRequired] = useState(false)

  return (
    <div className="stack">
      <TextInput id={`${idPrefix}-label`} labelText="Label" value={label} onChange={(e) => setLabel(e.target.value)} />
      <Select id={`${idPrefix}-type`} labelText="Datatype" value={datatype} onChange={(e) => setDatatype(e.target.value)}>
        {DATATYPES.map((d) => (
          <SelectItem key={d} value={d} text={d} />
        ))}
      </Select>
      <Checkbox
        id={`${idPrefix}-required`}
        labelText="Required (a missing value only warns)"
        checked={required}
        onChange={(_, { checked }) => setRequired(checked)}
      />
      <Button
        disabled={!label.trim()}
        onClick={() => {
          onSubmit(label, datatype, required)
          setLabel('')
        }}
      >
        {submitLabel}
      </Button>
    </div>
  )
}
