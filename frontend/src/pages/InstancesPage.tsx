import {
  Button,
  DataTable,
  InlineNotification,
  Select,
  SelectItem,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  TextInput,
} from '@carbon/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, ApiError, type AttributeInfo } from '../api'
import { useAuth } from '../auth'
import ExcelPanel from '../components/ExcelPanel'
import InstanceActions from '../components/InstanceActions'
import InstanceRelations, { instanceLabel } from '../components/InstanceRelations'

function inputType(a: AttributeInfo) {
  if (a.datatype === 'integer' || a.datatype === 'decimal') return 'number'
  if (a.datatype === 'date') return 'date'
  return 'text'
}

export default function InstancesPage() {
  const canEdit = useAuth().me.can_edit_data
  const qc = useQueryClient()
  const [classUri, setClassUri] = useState('')
  const [selectedInstance, setSelectedInstance] = useState('')
  const [values, setValues] = useState<Record<string, string>>({})
  const [notes, setNotes] = useState<{ kind: 'warning' | 'error' | 'success'; text: string }[]>([])

  const classes = useQuery({ queryKey: ['classes', 'published'], queryFn: () => api.classes(false) })
  const attributes = useQuery({
    queryKey: ['attributes', classUri],
    queryFn: () => api.attributes(classUri),
    enabled: !!classUri,
  })
  const instances = useQuery({
    queryKey: ['instances', classUri],
    queryFn: () => api.instances(classUri),
    enabled: !!classUri,
  })

  const create = useMutation({
    mutationFn: () => {
      const payload = Object.fromEntries(Object.entries(values).filter(([, v]) => v !== ''))
      return api.createInstance(classUri, payload)
    },
    onSuccess: (r) => {
      setNotes([
        { kind: 'success', text: 'Instance created' },
        ...r.warnings.map((w) => ({ kind: 'warning' as const, text: w })),
      ])
      setValues({})
      qc.invalidateQueries({ queryKey: ['instances', classUri] })
    },
    onError: (e) =>
      setNotes(
        (e instanceof ApiError ? e.violations : [String(e)]).map((text) => ({ kind: 'error' as const, text })),
      ),
  })

  const attrs = attributes.data ?? []
  const headers = attrs.map((a) => ({ key: a.uri, header: a.deprecated ? `${a.label} (deprecated)` : a.label }))
  const rows = (instances.data ?? []).map((i) => ({
    id: i.uri,
    ...Object.fromEntries(attrs.map((a) => [a.uri, String(i.values[a.uri] ?? '')])),
  }))

  return (
    <div className="stack">
      <h1>Instances</h1>
      <Select
        id="class-select"
        labelText="Class (published ontology)"
        value={classUri}
        onChange={(e) => {
          setClassUri(e.target.value)
          setSelectedInstance('')
          setValues({})
          setNotes([])
        }}
      >
        <SelectItem value="" text="Choose a class" />
        {(classes.data ?? []).filter((c) => !c.deprecated).map((c) => (
          <SelectItem key={c.uri} value={c.uri} text={c.label} />
        ))}
      </Select>

      {classUri && (
        <>
          {notes.map((n, i) => (
            <InlineNotification key={i} kind={n.kind} title={n.text} hideCloseButton lowContrast />
          ))}
          {canEdit && <section className="stack">
            <h4>New instance</h4>
            {attrs.filter((a) => !a.deprecated).map((a) => (
              <TextInput
                key={a.uri}
                id={a.uri}
                type={inputType(a)}
                labelText={`${a.label} (${a.datatype})${a.required ? ' *' : ''}`}
                value={values[a.uri] ?? ''}
                onChange={(e) => setValues({ ...values, [a.uri]: e.target.value })}
              />
            ))}
            <Button onClick={() => create.mutate()}>Create</Button>
          </section>}

          <ExcelPanel
            classUri={classUri}
            className={(classes.data ?? []).find((c) => c.uri === classUri)?.label ?? 'class'}
          />

          <DataTable rows={rows} headers={headers}>
            {({ rows, headers, getTableProps, getHeaderProps, getRowProps }) => (
              <Table {...getTableProps()}>
                <TableHead>
                  <TableRow>
                    {headers.map((h) => {
                      const { key, ...rest } = getHeaderProps({ header: h })
                      return (
                        <TableHeader key={key} {...rest}>
                          {h.header}
                        </TableHeader>
                      )
                    })}
                  </TableRow>
                </TableHead>
                <TableBody>
                  {rows.map((row) => {
                    const { key, ...rest } = getRowProps({ row })
                    return (
                      <TableRow key={key} {...rest}>
                        {row.cells.map((c) => (
                          <TableCell key={c.id}>{c.value}</TableCell>
                        ))}
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            )}
          </DataTable>

          {(instances.data ?? []).length > 0 && (
            <>
              <Select
                id="instance-select"
                labelText="Instance (to view and edit its relations)"
                value={selectedInstance}
                onChange={(e) => setSelectedInstance(e.target.value)}
              >
                <SelectItem value="" text="Choose an instance" />
                {(instances.data ?? []).map((i) => (
                  <SelectItem key={i.uri} value={i.uri} text={instanceLabel(i)} />
                ))}
              </Select>
              {instances.data!.find((i) => i.uri === selectedInstance) && (
                <InstanceActions
                  instance={instances.data!.find((i) => i.uri === selectedInstance)!}
                  attributes={attrs}
                  onDeleted={() => setSelectedInstance('')}
                />
              )}
              {instances.data!.find((i) => i.uri === selectedInstance) && (
                <InstanceRelations
                  classUri={instances.data!.find((i) => i.uri === selectedInstance)!.class}
                  instance={instances.data!.find((i) => i.uri === selectedInstance)!}
                />
              )}
            </>
          )}
        </>
      )}
    </div>
  )
}
