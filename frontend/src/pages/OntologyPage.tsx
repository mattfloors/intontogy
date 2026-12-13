import {
  Button,
  InlineNotification,
  StructuredListBody,
  StructuredListCell,
  StructuredListHead,
  StructuredListRow,
  StructuredListWrapper,
  Tag,
  TextInput,
  TreeNode,
  TreeView,
} from '@carbon/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, ApiError, type AttributeInfo, type ClassDescription } from '../api'
import { useAuth } from '../auth'
import AttributeForm from '../components/AttributeForm'
import ElementActions from '../components/ElementActions'
import PublishDialog from '../components/PublishDialog'
import RelationEditor from '../components/RelationEditor'

function ClassTree({
  classes,
  parent,
  onSelect,
}: {
  classes: ClassDescription[]
  parent: string | null
  onSelect: (uri: string) => void
}) {
  return (
    <>
      {classes
        .filter((c) => c.parent === parent)
        .map((c) => (
          <TreeNode
            key={c.uri}
            id={c.uri}
            value={c.uri}
            label={c.deprecated ? `${c.label} (deprecated)` : c.label}
            onSelect={() => onSelect(c.uri)}
          >
            <ClassTree classes={classes} parent={c.uri} onSelect={onSelect} />
          </TreeNode>
        ))}
    </>
  )
}

const attributeText = (a: AttributeInfo) =>
  `${a.label} (${a.datatype})${a.required ? ' *' : ''}${a.identifier ? ' · identifier' : ''}`
const Deprecated = ({ on }: { on: boolean }) => (on ? <Tag type="warm-gray">Deprecated</Tag> : null)

export default function OntologyPage() {
  const canEdit = useAuth().me.can_edit_ontology
  const qc = useQueryClient()
  const [selected, setSelected] = useState<string | null>(null)
  const [newClass, setNewClass] = useState('')
  const [reviewing, setReviewing] = useState(false)
  const [message, setMessage] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)

  const description = useQuery({ queryKey: ['describe'], queryFn: api.describe })

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['describe'] })
    qc.invalidateQueries({ queryKey: ['classes'] })
    qc.invalidateQueries({ queryKey: ['preview'] })
  }
  const result = (kind: 'success' | 'error', text: string) => setMessage({ kind, text })
  const onError = (e: unknown) => result('error', e instanceof ApiError ? e.message : String(e))

  const createClass = useMutation({
    mutationFn: () => api.createClass(newClass, selected),
    onSuccess: () => {
      setNewClass('')
      refresh()
    },
    onError,
  })
  const addAttribute = useMutation({
    mutationFn: (v: { label: string; datatype: string; required: boolean }) =>
      api.addAttribute(selected!, v.label, v.datatype, v.required),
    onSuccess: () => {
      result('success', 'Attribute added to the draft')
      refresh()
    },
    onError,
  })

  const list = description.data?.classes ?? []
  const isDraft = description.data?.draft ?? false
  const current = list.find((c) => c.uri === selected)
  const labelOf = (uri: string | null) => list.find((c) => c.uri === uri)?.label ?? uri
  const actionProps = { onResult: result, onChange: refresh }

  return (
    <div className="stack">
      <h1>
        Ontology <Tag type={isDraft ? 'magenta' : 'green'}>{isDraft ? 'Draft' : 'Published'}</Tag>
      </h1>
      <p>
        {isDraft
          ? 'Showing the draft. Changes are not visible in Instances until you publish.'
          : 'Showing the published version. Your next change starts a new draft.'}
      </p>
      {message && (
        <InlineNotification kind={message.kind} title={message.text} onCloseButtonClick={() => setMessage(null)} />
      )}
      <div className="split">
        <section className="stack">
          <h4>Classes</h4>
          {list.length === 0 ? (
            <p>No classes yet. Create the first one.</p>
          ) : (
            <TreeView label="Classes" hideLabel>
              <ClassTree classes={list} parent={null} onSelect={setSelected} />
            </TreeView>
          )}
          {canEdit && (<>
          <TextInput
            id="new-class"
            labelText={current ? `New subclass of ${current.label}` : 'New root class'}
            value={newClass}
            onChange={(e) => setNewClass(e.target.value)}
          />
          <Button disabled={!newClass.trim()} onClick={() => createClass.mutate()}>
            Add class
          </Button>
          {selected && (
            <Button kind="ghost" size="sm" onClick={() => setSelected(null)}>
              Clear selection
            </Button>
          )}
          <Button kind="primary" disabled={!isDraft} onClick={() => setReviewing(true)}>
            Review and publish
          </Button>
          </>)}
        </section>

        <section className="stack">
          {!current ? (
            <p>Select a class to see and edit its attributes and relations.</p>
          ) : (
            <>
              <h4 className="row">
                {current.label}
                {current.parent && <Tag type="outline">extends {labelOf(current.parent)}</Tag>}
                <Deprecated on={current.deprecated} />
                <ElementActions element={{ ...current, kind: 'class' }} {...actionProps} />
              </h4>

              <h5>Attributes</h5>
              {current.attributes.length === 0 ? (
                <p>No own attributes{current.parent ? ' (inherited ones are not listed here).' : '.'}</p>
              ) : (
                current.attributes.map((a) => (
                  <div key={a.uri} className="row">
                    {attributeText(a)}
                    <Deprecated on={a.deprecated} />
                    <ElementActions element={{ ...a, kind: 'attribute' }} {...actionProps} />
                  </div>
                ))
              )}

              <h5>Relations</h5>
              {current.relations.length === 0 ? (
                <p>No own relations.</p>
              ) : (
                <>
                  <StructuredListWrapper isCondensed aria-label="Relations">
                    <StructuredListHead>
                      <StructuredListRow head>
                        <StructuredListCell head>Relation</StructuredListCell>
                        <StructuredListCell head>Target</StructuredListCell>
                        <StructuredListCell head> </StructuredListCell>
                      </StructuredListRow>
                    </StructuredListHead>
                    <StructuredListBody>
                      {current.relations.map((r) => (
                        <StructuredListRow key={r.uri}>
                          <StructuredListCell>
                            {r.label}
                            {r.inverse_label && ` / ${r.inverse_label}`}
                            {r.single && ' (max 1)'} <Deprecated on={r.deprecated} />
                          </StructuredListCell>
                          <StructuredListCell>{labelOf(r.range)}</StructuredListCell>
                          <StructuredListCell>
                            <ElementActions element={{ ...r, kind: 'relation' }} {...actionProps} />
                          </StructuredListCell>
                        </StructuredListRow>
                      ))}
                    </StructuredListBody>
                  </StructuredListWrapper>

                  {current.relations.some((r) => r.attributes.length > 0) && <h5>Relation attributes</h5>}
                  {current.relations.flatMap((r) =>
                    r.attributes.map((a) => (
                      <div key={a.uri} className="row">
                        {r.label}: {attributeText(a)}
                        <Deprecated on={a.deprecated} />
                        <ElementActions element={{ ...a, kind: 'attribute' }} {...actionProps} />
                      </div>
                    )),
                  )}
                </>
              )}

              {canEdit && (<>
              <h5>New attribute</h5>
              <AttributeForm
                idPrefix="attr"
                submitLabel="Add attribute"
                onSubmit={(label, datatype, required) => addAttribute.mutate({ label, datatype, required })}
              />

              <RelationEditor
                classUri={current.uri}
                classes={list.filter((c) => !c.deprecated)}
                ownRelations={current.relations.filter((r) => !r.deprecated)}
                onResult={result}
                onChange={refresh}
              />
              </>)}
            </>
          )}
        </section>
      </div>

      <PublishDialog open={reviewing} onClose={() => setReviewing(false)} onResult={result} onChange={refresh} />
    </div>
  )
}
