import { CONTENT_TYPES, normalizeContentTypes, type ContentType } from './contentTypes'
import type { ManjuCollectTitle, SiteSettings, WorkResult } from '../types'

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
  /** Collect-library episode summary, e.g. 更新至40集. */
  episode_text?: string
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

function collectCoverUrl(item: ManjuCollectTitle): string {
  if (item.cover_local_path.trim()) {
    return `/api/manju-collect/covers?id=${item.id}`
  }
  return item.cover_url.trim()
}

function ratingFromCollectScore(score: string): {
  value: number | null
  votes: number | null
  text: string | null
} | null {
  const raw = score.trim()
  if (!raw) return null
  const match = raw.match(/(\d+(?:\.\d+)?)/)
  const parsed = match ? Number(match[1]) : NaN
  return {
    value: Number.isFinite(parsed) ? parsed : null,
    votes: null,
    text: raw,
  }
}

function collectSourceFromTitle(item: ManjuCollectTitle) {
  const title = item.title.trim() || item.external_id.trim()
  const code = item.external_id.trim() || null
  const coverUrl = collectCoverUrl(item)
  const images = coverUrl
    ? [{ kind: 'cover' as const, url: coverUrl, thumbnail_url: null, width: null, height: null }]
    : []
  const rating = ratingFromCollectScore(item.score)
  const episodeText = item.episode_text.trim() || null
  return {
    source_id: item.site_id,
    title,
    detail_url: item.detail_url.trim() || null,
    raw_code: code,
    release_date: null,
    images,
    details: {
      duration_minutes: null,
      duration_text: null,
      rating,
      makers: [],
      publishers: [],
      series: [],
      directors: [],
      actors: [],
      tags: item.tags.map((tag) => ({ kind: 'tag' as const, label: tag, url: null })),
    },
    magnet_hint: 'unavailable' as const,
    parse_status: 'summary',
    error: null,
    details_error: null,
    image_error: null,
    magnet_error: null,
    field_sources: {},
    detail_provider: null,
    detail_identity_verified: false,
    description: item.description.trim() || null,
    episode_text: episodeText,
  }
}

function preferCollectTitle(current: ManjuCollectTitle, candidate: ManjuCollectTitle): ManjuCollectTitle {
  const currentLocal = Boolean(current.cover_local_path.trim())
  const candidateLocal = Boolean(candidate.cover_local_path.trim())
  if (candidateLocal && !currentLocal) return candidate
  if (currentLocal && !candidateLocal) return current
  if (candidate.description.trim().length > current.description.trim().length) return candidate
  if (candidate.collected_at > current.collected_at) return candidate
  return current
}

/** Snapshot one collect-library row into a WorkResult so /meta can open offline. */
export function workFromCollectTitle(item: ManjuCollectTitle, workId: string): WorkResult {
  return workFromCollectTitles([item], workId)
}

/** Merge same-title collect rows from multiple sites into one WorkResult. */
export function workFromCollectTitles(items: readonly ManjuCollectTitle[], workId: string): WorkResult {
  const rows = items.filter((item) => item.site_id.trim())
  if (!rows.length) {
    return {
      work_id: workId,
      canonical_code: null,
      code: null,
      title: workId,
      release_date: null,
      release_date_conflict: false,
      actors: [],
      tags: [],
      magnet_hint: 'unavailable',
      cover: null,
      sources: [],
      magnets: [],
      excluded_torrents: [],
    }
  }

  const bySite = new Map<string, ManjuCollectTitle>()
  for (const item of rows) {
    const existing = bySite.get(item.site_id)
    bySite.set(item.site_id, existing ? preferCollectTitle(existing, item) : item)
  }
  const unique = [...bySite.values()].sort((left, right) => (
    right.collected_at - left.collected_at || right.id - left.id
  ))
  const primary = unique.reduce((best, item) => preferCollectTitle(best, item))
  const title = primary.title.trim() || primary.external_id.trim() || workId
  const code = primary.external_id.trim() || null
  const coverUrl = collectCoverUrl(primary)
  const tags = [...new Set(unique.flatMap((item) => item.tags.map((tag) => tag.trim()).filter(Boolean)))]

  return {
    work_id: workId,
    canonical_code: null,
    code,
    title,
    release_date: null,
    release_date_conflict: false,
    actors: [],
    tags,
    magnet_hint: 'unavailable',
    cover: coverUrl
      ? { source_id: primary.site_id, kind: 'cover', url: coverUrl, thumbnail_url: null, width: null, height: null }
      : null,
    sources: unique.map((item) => collectSourceFromTitle(item)),
    magnets: [],
    excluded_torrents: [],
  }
}

/** Last-resort detail page body when live enrichment fails but navigation seed remains. */
export function workFromMetaSeed(
  kind: ContentType,
  key: string,
  seed: MetaDetailSeed,
): WorkResult | null {
  const title = (seed.title || key).trim()
  const code = (seed.code || '').trim() || null
  const detailUrl = (seed.detail_url || '').trim() || null
  const sourceId = (seed.source || '').trim()
  if (!title && !detailUrl) return null
  const workId = (seed.work_id || '').trim() || metaFallbackWorkId(kind, key)
  return {
    work_id: workId,
    canonical_code: null,
    code,
    title: title || key,
    release_date: null,
    release_date_conflict: false,
    actors: [],
    tags: [],
    magnet_hint: 'unavailable',
    cover: null,
    sources: sourceId || detailUrl
      ? [
          {
            source_id: sourceId || 'unknown',
            title: title || key,
            detail_url: detailUrl,
            raw_code: code,
            release_date: null,
            images: [],
            magnet_hint: 'unavailable',
            parse_status: 'summary',
            error: null,
            description: null,
          },
        ]
      : [],
    magnets: [],
    excluded_torrents: [],
  }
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
