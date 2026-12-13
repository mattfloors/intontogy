export type ClassInfo = { uri: string; label: string; parent: string | null; deprecated: boolean }
export type AttributeInfo = {
  uri: string
  label: string
  datatype: string
  required: boolean
  deprecated: boolean
  identifier: boolean
}
export type RelationInfo = {
  uri: string
  label: string
  range: string
  single: boolean
  inverse_label: string | null
  attributes: AttributeInfo[]
  deprecated: boolean
}
export type ClassDescription = ClassInfo & { attributes: AttributeInfo[]; relations: RelationInfo[] }
export type Description = { draft: boolean; classes: ClassDescription[] }
export type InstanceRelation = {
  relation: string
  label: string
  direction: 'in' | 'out'
  other: string
  link: { source: string; relation: string; target: string }
  values: Record<string, unknown>
}
export type HistoryEvent = {
  action: 'create' | 'update' | 'delete' | 'link' | 'unlink' | 'action'
  at: string
  actor: string
  detail: Record<string, unknown>
}
export type Usage = {
  uri: string
  kind: 'class' | 'attribute' | 'relation'
  label: string
  instances: number
  values: number
  links: number
  subclasses?: string[]
  referenced_by?: string[]
  actions?: string[]
  blockers: string[]
  can_delete: boolean
}
export type PublishChange = {
  uri: string
  kind: string
  label: string
  owner: string | null
  change: 'added' | 'changed' | 'removed'
  details: string[]
  usage: { instances?: number; values?: number; links?: number }
}
export type PublishPreview = { has_draft: boolean; changes: PublishChange[]; blockers: string[] }
export type VersionChange = {
  uri: string
  kind: string
  label: string
  owner: string | null
  change: 'added' | 'changed' | 'removed'
  details: string[]
}
export type OntologyVersion = {
  version: number
  at: string
  actor: string
  note: string
  added: number
  changed: number
  removed: number
  changes: VersionChange[]
}
export type MaximoStatus = {
  source: string
  counts: { locations: number; classifications: number; assets: number; workorders: number }
  maximo_sites: string[]
  ready: boolean
  missing: string[]
}
export type PrepareResult = {
  created: { kind: string; label: string; owner: string | null }[]
  has_draft: boolean
}
export type ImportReport = {
  committed: boolean
  site: string
  maximo_site: string
  objects: Record<string, { created: number; updated: number; unchanged: number; errors: number }>
  links: { added: number; removed: number; errors: number }
  missing_in_source: number
  problems: string[]
}
export type ExcelRowIssue = { row: number; messages: string[] }
export type ExcelReport = {
  applied: boolean
  rows: number
  created: number
  updated: number
  unchanged: number
  errors: ExcelRowIssue[]
  warnings: ExcelRowIssue[]
}
export type ActionParam = {
  id: string
  label: string
  kind: 'value' | 'instance'
  datatype?: string
  class?: string
  required: boolean
}
export type ValueSource = { param: string } | { value: string }
export type Ref = { param: string } | { rule: string }
export type ActionRule =
  | { type: 'create_instance'; id: string; class: string; set: Record<string, ValueSource> }
  | { type: 'update_instance'; target: Ref; set: Record<string, ValueSource> }
  | { type: 'delete_instance'; target: Ref }
  | { type: 'create_link' | 'delete_link'; relation: string; source: Ref; target: Ref }
  | { type: 'copy_links'; relation: string; direction: 'out' | 'in'; mode: 'copy' | 'move'; from: Ref; to: Ref }
export type ActionCriterion = { param: string; attribute?: string; operator: string; value?: string; message: string }
export type ActionDefinition = { parameters: ActionParam[]; criteria: ActionCriterion[]; rules: ActionRule[] }
export type ActionType = {
  uri: string
  label: string
  description: string
  required_role: 'data-editor' | 'ontology-admin'
  deprecated: boolean
  definition: ActionDefinition
}
export type ActionResult = { committed: boolean; effects: string[]; warnings: string[] }
export type Instance = { uri: string; class: string; label: string; values: Record<string, unknown> }

export const DATATYPES = ['string', 'integer', 'decimal', 'boolean', 'date'] as const
export const SITE = 'site-a' // TODO: site selector

export type Me = {
  name: string
  roles: string[]
  sites: string[]
  can_edit_ontology: boolean
  can_edit_data: boolean
}

let tokenProvider: () => Promise<string | undefined> = async () => undefined
let onUnauthorized: () => void = () => {}
export const setTokenProvider = (f: typeof tokenProvider) => (tokenProvider = f)
export const setUnauthorizedHandler = (f: () => void) => (onUnauthorized = f)

export class ApiError extends Error {
  violations: string[]

  constructor(violations: string[]) {
    super(violations.join('; '))
    this.violations = violations
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = await tokenProvider()
  const res = await fetch(path, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...init?.headers,
    },
  })
  if (res.status === 401) onUnauthorized() // expired or missing login: go sign in again
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    const violations: string[] = body.violations ?? [body.detail ?? res.statusText]
    throw new ApiError(violations)
  }
  return res.json()
}

const q = (params: Record<string, string>) => '?' + new URLSearchParams(params).toString()

async function authHeaders(): Promise<Record<string, string>> {
  const token = await tokenProvider()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

async function failWith(res: Response): Promise<never> {
  if (res.status === 401) onUnauthorized()
  const body = await res.json().catch(() => ({}))
  throw new ApiError(body.violations ?? [body.detail ?? res.statusText])
}

/** Downloads a file the browser would otherwise be unable to fetch with the bearer token. */
async function download(path: string, filename: string): Promise<void> {
  const res = await fetch(path, { headers: await authHeaders() })
  if (!res.ok) return failWith(res)
  const url = URL.createObjectURL(await res.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

export const api = {
  me: () => request<Me>('/api/me'),
  describe: () => request<Description>('/api/ontology/describe?draft=true'),
  addRelationAttribute: (relationUri: string, label: string, datatype: string, required: boolean) =>
    request<{ uri: string }>(`/api/ontology/relations/attributes${q({ relation_uri: relationUri })}`, {
      method: 'POST',
      body: JSON.stringify({ label, datatype, required }),
    }),
  classes: (draft: boolean) => request<ClassInfo[]>(`/api/ontology/classes${q({ draft: String(draft) })}`),
  createClass: (label: string, parent: string | null) =>
    request<{ uri: string }>('/api/ontology/classes', {
      method: 'POST',
      body: JSON.stringify({ label, parent }),
    }),
  attributes: (classUri: string) =>
    request<AttributeInfo[]>(`/api/ontology/classes/attributes${q({ class_uri: classUri })}`),
  addAttribute: (classUri: string, label: string, datatype: string, required: boolean) =>
    request<{ uri: string }>(`/api/ontology/classes/attributes${q({ class_uri: classUri })}`, {
      method: 'POST',
      body: JSON.stringify({ label, datatype, required }),
    }),
  relations: (classUri: string) =>
    request<RelationInfo[]>(`/api/ontology/classes/relations${q({ class_uri: classUri })}`),
  addRelation: (
    classUri: string,
    label: string,
    rangeUri: string,
    single: boolean,
    inverseLabel: string | null,
  ) =>
    request<{ uri: string }>(`/api/ontology/classes/relations${q({ class_uri: classUri })}`, {
      method: 'POST',
      body: JSON.stringify({ label, range_uri: rangeUri, single, inverse_label: inverseLabel }),
    }),
  updateClass: (uri: string, patch: { label?: string }) =>
    request<{ ok: boolean }>(`/api/ontology/classes${q({ class_uri: uri })}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  updateAttribute: (uri: string, patch: { label?: string; required?: boolean; datatype?: string; identifier?: boolean }) =>
    request<{ ok: boolean }>(`/api/ontology/classes/attributes${q({ attribute_uri: uri })}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  // inverse_label: omit to leave it, null/'' to remove it, text to set it.
  updateRelation: (
    uri: string,
    patch: { label?: string; single?: boolean; inverse_label?: string | null },
  ) =>
    request<{ ok: boolean }>(`/api/ontology/classes/relations${q({ relation_uri: uri })}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deprecate: (uri: string, deprecated: boolean) =>
    request<{ ok: boolean }>(`/api/ontology/deprecate${q({ element_uri: uri, deprecated: String(deprecated) })}`, {
      method: 'POST',
    }),
  deleteElement: (uri: string) =>
    request<{ ok: boolean }>(`/api/ontology/elements${q({ element_uri: uri })}`, { method: 'DELETE' }),
  usage: (uri: string) => request<Usage>(`/api/ontology/usage${q({ element_uri: uri })}`),
  previewPublish: () => request<PublishPreview>('/api/ontology/publish/preview'),
  discardDraft: () => request<{ ok: boolean }>('/api/ontology/draft/discard', { method: 'POST' }),
  publish: (note?: string) =>
    request<{ version: number }>('/api/ontology/publish', {
      method: 'POST',
      body: JSON.stringify({ note: note || null }),
    }),
  excelDownload: (classUri: string, template: boolean, filename: string) =>
    download(`/api/sites/${SITE}/excel/export${q({ class_uri: classUri, template: String(template) })}`, filename),
  excelImport: async (classUri: string, file: File, apply: boolean): Promise<ExcelReport> => {
    const res = await fetch(`/api/sites/${SITE}/excel/import${q({ class_uri: classUri, apply: String(apply) })}`, {
      method: 'POST',
      headers: await authHeaders(),
      body: file,
    })
    if (!res.ok) return failWith(res)
    return res.json()
  },
  listActions: (draft: boolean) => request<ActionType[]>(`/api/ontology/actions${q({ draft: String(draft) })}`),
  createAction: (body: Pick<ActionType, 'label' | 'description' | 'required_role' | 'definition'>) =>
    request<{ uri: string }>('/api/ontology/actions', { method: 'POST', body: JSON.stringify(body) }),
  updateAction: (uri: string, body: Partial<Pick<ActionType, 'label' | 'description' | 'required_role' | 'definition' | 'deprecated'>>) =>
    request<{ ok: boolean }>(`/api/ontology/actions${q({ action_uri: uri })}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  deleteAction: (uri: string) =>
    request<{ ok: boolean }>(`/api/ontology/actions${q({ action_uri: uri })}`, { method: 'DELETE' }),
  runAction: (uri: string, parameters: Record<string, unknown>, commit: boolean) =>
    request<ActionResult>(`/api/sites/${SITE}/actions/run${q({ action_uri: uri, commit: String(commit) })}`, {
      method: 'POST',
      body: JSON.stringify({ parameters }),
    }),
  maximoStatus: () => request<MaximoStatus>('/api/connectors/maximo/status'),
  maximoPrepare: () => request<PrepareResult>('/api/connectors/maximo/prepare', { method: 'POST' }),
  maximoImport: (maximoSite: string, commit: boolean) =>
    request<ImportReport>(`/api/sites/${SITE}/maximo/import${q({ commit: String(commit) })}`, {
      method: 'POST',
      body: JSON.stringify({ maximo_site: maximoSite }),
    }),
  versions: () => request<OntologyVersion[]>('/api/ontology/versions'),
  restoreVersion: (version: number) =>
    request<{ ok: boolean }>(`/api/ontology/versions/restore${q({ version: String(version) })}`, { method: 'POST' }),
  diffVersions: (older: number, newer: number) =>
    request<VersionChange[]>(`/api/ontology/versions/diff${q({ older: String(older), newer: String(newer) })}`),
  instances: (classUri: string) =>
    request<Instance[]>(`/api/sites/${SITE}/instances${q({ class_uri: classUri })}`),
  createInstance: (classUri: string, values: Record<string, unknown>) =>
    request<{ uri: string; warnings: string[] }>(`/api/sites/${SITE}/instances`, {
      method: 'POST',
      body: JSON.stringify({ class_uri: classUri, values }),
    }),
  link: (source: string, relation: string, target: string, values: Record<string, unknown>) =>
    request<{ warnings: string[] }>(`/api/sites/${SITE}/links`, {
      method: 'POST',
      body: JSON.stringify({ source, relation, target, values }),
    }),
  updateInstance: (instance: string, values: Record<string, unknown | null>) =>
    request<{ warnings: string[] }>(`/api/sites/${SITE}/instances${q({ instance })}`, {
      method: 'PATCH',
      body: JSON.stringify({ values }),
    }),
  instanceImpact: (instance: string) =>
    request<{ outgoing: number; incoming: number }>(`/api/sites/${SITE}/instances/impact${q({ instance })}`),
  deleteInstance: (instance: string) =>
    request<{ removed_links: { outgoing: number; incoming: number } }>(
      `/api/sites/${SITE}/instances${q({ instance })}`,
      { method: 'DELETE' },
    ),
  unlink: (source: string, relation: string, target: string) =>
    request<{ ok: boolean }>(`/api/sites/${SITE}/links${q({ source, relation, target })}`, { method: 'DELETE' }),
  history: (instance: string) =>
    request<HistoryEvent[]>(`/api/sites/${SITE}/history${q({ instance })}`),
  instanceRelations: (instance: string) =>
    request<InstanceRelation[]>(`/api/sites/${SITE}/relations${q({ instance })}`),
}
