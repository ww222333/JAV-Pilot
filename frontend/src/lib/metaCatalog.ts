import { CONTENT_TYPES, normalizeContentTypes, type ContentType } from './contentTypes'
import type { SiteSettings, WorkResult } from '../types'

const MANJU_SOURCE_IDS = new Set([
  'huangguoai',
  'huangguodrama',
  'crdj91',
  'aihuangdou',
  'javday-manju',
])

export type MetaDetailSeed = {
  work_id?: string
  code?: string
  title?: string
  source?: string
  detail_url?: string
  q?: string
}

export function metaCatalogPath(kind: ContentType, key: string): string {
  return `/meta/${kind}/${encodeURIComponent(key)}`
}

/** Stable record id when a catalog entry is opened without a stored work_id. */
export function metaFallbackWorkId(kind: string, key: string): string {
  const raw = `${kind}:${key}`
  let hash = 2166136261
  for (let index = 0; index < raw.length; index += 1) {
    hash ^= raw.charCodeAt(index)
    hash = Math.imul(hash, 16777619)
  }
  const body = (hash >>> 0).toString(16).padStart(8, '0')
  return `record:meta${body}`
}

export function metaKeyForWork(result: WorkResult, kind: ContentType): string {
  if (kind === 'jav') {
    const code = (result.canonical_code || result.code || '').trim()
    if (code) return code
  }
  const title = result.title.trim()
  if (title) return title
  return (result.code || result.canonical_code || result.work_id).trim()
}

export function metaKindForWork(
  result: WorkResult,
  sites: readonly SiteSettings[] | undefined,
  activeContentTypes: readonly ContentType[] = CONTENT_TYPES,
): ContentType {
  const selected = normalizeContentTypes(activeContentTypes, [...CONTENT_TYPES])
  if (selected.length === 1) return selected[0]

  const primary = result.sources.find((source) => source.detail_url?.trim()) ?? result.sources[0]
  const site = primary
    ? sites?.find((item) => item.id === primary.source_id)
    : undefined
  const siteTypes = normalizeContentTypes(site?.content_types, [])
  if (siteTypes.length === 1) return siteTypes[0]
  if (siteTypes.includes('tv') || (primary && MANJU_SOURCE_IDS.has(primary.source_id))) {
    return 'tv'
  }
  if (siteTypes.includes('domestic') && !siteTypes.includes('jav')) {
    return 'domestic'
  }
  const code = (result.canonical_code || result.code || '').trim()
  if (code && /^[A-Za-z0-9][A-Za-z0-9._\-]*$/.test(code) && /[A-Za-z]/.test(code) && /\d/.test(code)) {
    return 'jav'
  }
  if (selected.includes('tv')) return 'tv'
  return selected[0] ?? 'jav'
}

/** Clean catalog URL only — seed travels in router state, not the query string. */
export function buildMetaDetailHref(
  result: WorkResult,
  options: {
    sites?: readonly SiteSettings[]
    contentTypes?: readonly ContentType[]
  } = {},
): string {
  const kind = metaKindForWork(result, options.sites, options.contentTypes)
  const key = metaKeyForWork(result, kind)
  return metaCatalogPath(kind, key)
}

export function buildMetaDetailSeed(result: WorkResult): MetaDetailSeed {
  const code = (result.canonical_code || result.code || '').trim()
  const title = result.title.trim()
  const primary = result.sources.find((source) => source.detail_url?.trim())
  const seed: MetaDetailSeed = {
    work_id: result.work_id,
    q: title || code || undefined,
  }
  if (code) seed.code = code
  if (title) seed.title = title
  if (primary?.detail_url) {
    seed.detail_url = primary.detail_url
    seed.source = primary.source_id
  }
  return seed
}

function metaSeedStorageKey(kind: string, key: string): string {
  return `jav-pilot:meta-seed:${kind}:${key}`
}

/** Stash seed for window.open / new-tab opens that cannot carry router state. */
export function stashMetaSeed(kind: ContentType, key: string, seed: MetaDetailSeed): void {
  try {
    sessionStorage.setItem(metaSeedStorageKey(kind, key), JSON.stringify(seed))
  } catch {
    // Private mode may block storage; catalog reopen still works after first save.
  }
}

export function takeStashedMetaSeed(kind: ContentType, key: string): MetaDetailSeed | null {
  const storageKey = metaSeedStorageKey(kind, key)
  try {
    const raw = sessionStorage.getItem(storageKey)
    if (!raw) return null
    sessionStorage.removeItem(storageKey)
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
    return parsed as MetaDetailSeed
  } catch {
    return null
  }
}
