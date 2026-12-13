import { Button, InlineNotification, Select, SelectItem, TextInput, StructuredListBody, StructuredListCell, StructuredListRow, StructuredListWrapper, Tag } from '@carbon/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useAuth } from '../auth'
import { api, ApiError, type Instance } from '../api'

/** The instance's identifier attribute (chosen in the ontology editor), computed by the server. */
export function instanceLabel(i: Instance): string {
  return i.label
}

type Props = { classUri: string; instance: Instance }

export default function InstanceRelations({ classUri, instance }: Props) {
  const qc = useQueryClient()
  const canEdit = useAuth().me.can_edit_data
  const [relation, setRelation] = useState('')
  const [target, setTarget] = useState('')
  const [attrValues, setAttrValues] = useState<Record<string, string>>({})
  const [warnings, setWarnings] = useState<string[]>([])
  const [errors, setErrors] = useState<string[]>([])

  const relations = useQuery({ queryKey: ['relation-types', classUri], queryFn: () => api.relations(classUri) })
  const existing = useQuery({
    queryKey: ['instance-relations', instance.uri],
    queryFn: () => api.instanceRelations(instance.uri),
  })
  const chosen = relations.data?.find((r) => r.uri === relation)
  const candidates = useQuery({
    queryKey: ['instances', chosen?.range],
    queryFn: () => api.instances(chosen!.range),
    enabled: !!chosen,
  })
  const labels = useQuery({ queryKey: ['classes', 'published'], queryFn: () => api.classes(false) })
  const labelOf = (uri: string) => labels.data?.find((c) => c.uri === uri)?.label ?? uri

  const link = useMutation({
    mutationFn: () =>
      api.link(
        instance.uri,
        relation,
        target,
        Object.fromEntries(Object.entries(attrValues).filter(([, v]) => v !== '')),
      ),
    onSuccess: (r) => {
      setErrors([])
      setWarnings(r.warnings)
      setTarget('')
      setAttrValues({})
      qc.invalidateQueries({ queryKey: ['instance-relations'] })
      qc.invalidateQueries({ queryKey: ['history'] })
    },
    onError: (e) => setErrors(e instanceof ApiError ? e.violations : [String(e)]),
  })

  const unlink = useMutation({
    mutationFn: (l: { source: string; relation: string; target: string }) =>
      api.unlink(l.source, l.relation, l.target),
    onSuccess: () => {
      setErrors([])
      qc.invalidateQueries({ queryKey: ['instance-relations'] })
      qc.invalidateQueries({ queryKey: ['history'] })
    },
    onError: (e) => setErrors(e instanceof ApiError ? e.violations : [String(e)]),
  })

  // Names for the other end of existing relations (any class), resolved from cached instance lists.
  const nameOf = (uri: string) => {
    for (const [, data] of qc.getQueriesData<Instance[]>({ queryKey: ['instances'] })) {
      const hit = data?.find((i) => i.uri === uri)
      if (hit) return instanceLabel(hit)
    }
    return uri.slice(-8)
  }

  return (
    <section className="stack">
      <h4>
        Relations of <Tag type="blue">{instanceLabel(instance)}</Tag>
      </h4>
      {(existing.data ?? []).length === 0 ? (
        <p>No relations yet.</p>
      ) : (
        <StructuredListWrapper isCondensed aria-label="Relations">
          <StructuredListBody>
            {existing.data!.map((r) => (
              <StructuredListRow key={`${r.direction}-${r.relation}-${r.other}`}>
                <StructuredListCell>{r.direction === 'out' ? '→' : '←'}</StructuredListCell>
                <StructuredListCell>{r.label}</StructuredListCell>
                <StructuredListCell>{nameOf(r.other)}</StructuredListCell>
                <StructuredListCell>
                  {Object.entries(r.values).map(([k, v]) => `${k}: ${v}`).join(', ')}
                </StructuredListCell>
                <StructuredListCell>
                  {canEdit && <Button
                    size="sm"
                    kind="danger--ghost"
                    onClick={() => unlink.mutate(r.link)}
                  >
                    Unlink
                  </Button>}
                </StructuredListCell>
              </StructuredListRow>
            ))}
          </StructuredListBody>
        </StructuredListWrapper>
      )}

      {!canEdit ? null : <>
      {warnings.map((t, i) => (
        <InlineNotification key={`w${i}`} kind="warning" title={t} hideCloseButton lowContrast />
      ))}
      {errors.map((t, i) => (
        <InlineNotification key={i} kind="error" title={t} hideCloseButton lowContrast />
      ))}
      <Select id="link-relation" labelText="Add relation" value={relation} onChange={(e) => { setRelation(e.target.value); setTarget(''); setAttrValues({}); setWarnings([]) }}>
        <SelectItem value="" text="Choose a relation" />
        {(relations.data ?? []).filter((r) => !r.deprecated).map((r) => (
          <SelectItem key={r.uri} value={r.uri} text={`${r.label} → ${labelOf(r.range)}`} />
        ))}
      </Select>
      {chosen && (
        <Select id="link-target" labelText={`Target (${labelOf(chosen.range)})`} value={target} onChange={(e) => setTarget(e.target.value)}>
          <SelectItem value="" text="Choose an instance" />
          {(candidates.data ?? []).map((i) => (
            <SelectItem key={i.uri} value={i.uri} text={instanceLabel(i)} />
          ))}
        </Select>
      )}
      {chosen?.attributes.filter((a) => !a.deprecated).map((a) => (
        <TextInput
          key={a.uri}
          id={`link-attr-${a.uri}`}
          type={a.datatype === 'integer' || a.datatype === 'decimal' ? 'number' : a.datatype === 'date' ? 'date' : 'text'}
          labelText={`${a.label} (${a.datatype})${a.required ? ' *' : ''}`}
          value={attrValues[a.uri] ?? ''}
          onChange={(e) => setAttrValues({ ...attrValues, [a.uri]: e.target.value })}
        />
      ))}
      <Button disabled={!relation || !target} onClick={() => link.mutate()}>
        Link
      </Button>
      </>}
    </section>
  )
}
