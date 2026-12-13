import type {
  FieldSource,
  RelatedRef,
  WorkImage,
  WorkResult,
  WorkSource,
  WorkSourceDetails,
} from '../types'

/** Virtual source id for the field-merged view on the detail page. */
export const MERGED_SOURCE_ID = '__merged__'

export type MergeFieldId =
  | 'title'
  | 'description'
  | 'tags'
  | 'actors'
  | 'makers'
  | 'publishers'
  | 'directors'
  | 'series'
  | 'release_date'
  | 'duration'
  | 'rating'
  | 'cover'
  | 'episode_text'

export type SourceMergeMap = Partial<Record<MergeFieldId, string>>

export const MERGE_FIELD_ORDER: readonly MergeFieldId[] = [
  'title',
  'description',
  'actors',
  'makers',
  'publishers',
  'release_date',
  'duration',
  'tags',
  'series',
  'directors',
  'rating',
  'cover',
  'episode_text',
] as const

const STORAGE_PREFIX = 'jav-pilot:source-merge:'

export type MergeFieldValue =
  | { kind: 'text'; text: string }
  | { kind: 'list'; labels: string[] }
  | { kind: 'image'; url: string; thumbnail_url: string | null }

function emptyDetails(): WorkSourceDetails {
  return {
    duration_minutes: null,
    duration_text: null,
    rating: null,
    makers: [],
    publishers: [],
    series: [],
    directors: [],
    actors: [],
    tags: [],
  }
}

function relatedLabels(items: RelatedRef[] | undefined): string[] {
  if (!items?.length) return []
  return [...new Set(items.map((item) => item.label.trim()).filter(Boolean))]
}

function coverImage(source: WorkSource): WorkImage | null {
  const cover = source.images.find((image) => image.kind === 'cover' && image.url.trim())
  if (cover) return cover
  const any = source.images.find((image) => image.url.trim())
  return any ?? null
}

function durationText(source: WorkSource): string {
  const details = source.details
  if (!details) return ''
  if (details.duration_text?.trim()) return details.duration_text.trim()
  if (details.duration_minutes != null && details.duration_minutes > 0) {
    return String(details.duration_minutes)
  }
  return ''
}

function ratingText(source: WorkSource): string {
  const rating = source.details?.rating
  if (!rating) return ''
  if (rating.text?.trim()) return rating.text.trim()
  if (rating.value != null && Number.isFinite(rating.value)) {
    return String(rating.value)
  }
  return ''
}

export function mergeFieldLabel(field: MergeFieldId): string {
  switch (field) {
    case 'title':
      return '标题'
    case 'description':
      return '剧情'
    case 'tags':
      return '标签'
    case 'actors':
      return '演员'
    case 'makers':
      return '制作商'
    case 'publishers':
      return '发行商'
    case 'directors':
      return '导演'
    case 'series':
      return '系列'
    case 'release_date':
      return '发行日期'
    case 'duration':
      return '时长'
    case 'rating':
      return '评分'
    case 'cover':
      return '封面'
    case 'episode_text':
      return '剧集'
    default: {
      const _exhaustive: never = field
      return _exhaustive
    }
  }
}

export function fieldValueKey(value: MergeFieldValue): string {
  if (value.kind === 'text') return `t:${value.text}`
  if (value.kind === 'list') return `l:${value.labels.join('\u0001')}`
  return `i:${value.url}`
}

export function displayMergeValue(value: MergeFieldValue): string {
  if (value.kind === 'text') return value.text
  if (value.kind === 'list') return value.labels.join('、')
  return value.url
}

export function getSourceFieldValue(
  source: WorkSource,
  field: MergeFieldId,
): MergeFieldValue | null {
  switch (field) {
    case 'title': {
      const text = source.title.trim()
      return text ? { kind: 'text', text } : null
    }
    case 'description': {
      const text = (source.description || '').trim()
      return text ? { kind: 'text', text } : null
    }
    case 'release_date': {
      const text = (source.release_date || '').trim()
      return text ? { kind: 'text', text } : null
    }
    case 'duration': {
      const text = durationText(source)
      return text ? { kind: 'text', text } : null
    }
    case 'rating': {
      const text = ratingText(source)
      return text ? { kind: 'text', text } : null
    }
    case 'episode_text': {
      const text = (source.episode_text || '').trim()
      return text ? { kind: 'text', text } : null
    }
    case 'tags': {
      const labels = relatedLabels(source.details?.tags)
      return labels.length ? { kind: 'list', labels } : null
    }
    case 'actors': {
      const labels = relatedLabels(source.details?.actors)
      return labels.length ? { kind: 'list', labels } : null
    }
    case 'makers': {
      const labels = relatedLabels(source.details?.makers)
      return labels.length ? { kind: 'list', labels } : null
    }
    case 'publishers': {
      const labels = relatedLabels(source.details?.publishers)
      return labels.length ? { kind: 'list', labels } : null
    }
    case 'directors': {
      const labels = relatedLabels(source.details?.directors)
      return labels.length ? { kind: 'list', labels } : null
    }
    case 'series': {
      const labels = relatedLabels(source.details?.series)
      return labels.length ? { kind: 'list', labels } : null
    }
    case 'cover': {
      const image = coverImage(source)
      if (!image) return null
      return {
        kind: 'image',
        url: image.url,
        thumbnail_url: image.thumbnail_url,
      }
    }
    default: {
      const _exhaustive: never = field
      return _exhaustive
    }
  }
}

export function fieldsWithAnyValue(sources: readonly WorkSource[]): MergeFieldId[] {
  return MERGE_FIELD_ORDER.filter((field) =>
    sources.some((source) => getSourceFieldValue(source, field) != null),
  )
}

/** Default pick: first source that has a non-empty value for each field. */
export function defaultMergeMap(sources: readonly WorkSource[]): SourceMergeMap {
  const map: SourceMergeMap = {}
  for (const field of fieldsWithAnyValue(sources)) {
    const hit = sources.find((source) => getSourceFieldValue(source, field) != null)
    if (hit) map[field] = hit.source_id
  }
  return map
}

function storageKey(workId: string): string {
  return `${STORAGE_PREFIX}${workId}`
}

export function loadMergeMap(workId: string, sources: readonly WorkSource[]): SourceMergeMap {
  const defaults = defaultMergeMap(sources)
  const ids = new Set(sources.map((source) => source.source_id))
  try {
    const raw = globalThis.localStorage?.getItem(storageKey(workId))
    if (!raw) return defaults
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return defaults
    const next: SourceMergeMap = { ...defaults }
    for (const [field, sourceId] of Object.entries(parsed as Record<string, unknown>)) {
      if (!MERGE_FIELD_ORDER.includes(field as MergeFieldId)) continue
      if (typeof sourceId !== 'string' || !ids.has(sourceId)) continue
      if (getSourceFieldValue(
        sources.find((source) => source.source_id === sourceId)!,
        field as MergeFieldId,
      ) == null) {
        continue
      }
      next[field as MergeFieldId] = sourceId
    }
    return next
  } catch {
    return defaults
  }
}

export function saveMergeMap(workId: string, map: SourceMergeMap): void {
  try {
    globalThis.localStorage?.setItem(storageKey(workId), JSON.stringify(map))
  } catch {
    // Private mode may block storage; in-memory merge still works this session.
  }
}

export function mergeMapsEqual(left: SourceMergeMap, right: SourceMergeMap): boolean {
  const keys = new Set([...Object.keys(left), ...Object.keys(right)] as MergeFieldId[])
  for (const key of keys) {
    if ((left[key] || '') !== (right[key] || '')) return false
  }
  return true
}

export function countMergeChanges(base: SourceMergeMap, draft: SourceMergeMap): number {
  const keys = new Set([...Object.keys(base), ...Object.keys(draft)] as MergeFieldId[])
  let count = 0
  for (const key of keys) {
    if ((base[key] || '') !== (draft[key] || '')) count += 1
  }
  return count
}

function pickSource(
  sources: readonly WorkSource[],
  map: SourceMergeMap,
  field: MergeFieldId,
): WorkSource | null {
  const wanted = map[field]
  if (wanted) {
    const match = sources.find((source) => source.source_id === wanted)
    if (match && getSourceFieldValue(match, field) != null) return match
  }
  return sources.find((source) => getSourceFieldValue(source, field) != null) ?? null
}

function copyRelated(items: RelatedRef[] | undefined): RelatedRef[] {
  return (items || []).map((item) => ({ ...item }))
}

/** Build a virtual WorkSource that reflects the field→site merge map. */
export function buildMergedSource(work: WorkResult, map: SourceMergeMap): WorkSource {
  const sources = work.sources
  const titleSource = pickSource(sources, map, 'title')
  const descriptionSource = pickSource(sources, map, 'description')
  const releaseSource = pickSource(sources, map, 'release_date')
  const durationSource = pickSource(sources, map, 'duration')
  const ratingSource = pickSource(sources, map, 'rating')
  const tagsSource = pickSource(sources, map, 'tags')
  const actorsSource = pickSource(sources, map, 'actors')
  const makersSource = pickSource(sources, map, 'makers')
  const publishersSource = pickSource(sources, map, 'publishers')
  const directorsSource = pickSource(sources, map, 'directors')
  const seriesSource = pickSource(sources, map, 'series')
  const coverSource = pickSource(sources, map, 'cover')
  const episodeSource = pickSource(sources, map, 'episode_text')
  // Prefer a detail URL from title / cover / first source that has one.
  const detailHost =
    titleSource?.detail_url
    || coverSource?.detail_url
    || descriptionSource?.detail_url
    || sources.find((source) => source.detail_url)?.detail_url
    || null

  const details: WorkSourceDetails = {
    ...emptyDetails(),
    duration_minutes: durationSource?.details?.duration_minutes ?? null,
    duration_text: durationSource?.details?.duration_text ?? null,
    rating: ratingSource?.details?.rating
      ? { ...ratingSource.details.rating }
      : null,
    makers: copyRelated(makersSource?.details?.makers),
    publishers: copyRelated(publishersSource?.details?.publishers),
    series: copyRelated(seriesSource?.details?.series),
    directors: copyRelated(directorsSource?.details?.directors),
    actors: copyRelated(actorsSource?.details?.actors),
    tags: copyRelated(tagsSource?.details?.tags),
  }

  const images: WorkImage[] = []
  const cover = coverSource ? coverImage(coverSource) : null
  if (cover) {
    images.push({
      kind: 'cover',
      url: cover.url,
      thumbnail_url: cover.thumbnail_url,
      width: cover.width,
      height: cover.height,
    })
  }

  const field_sources: Record<string, FieldSource> = {}
  const assignProvenance = (field: MergeFieldId, source: WorkSource | null) => {
    if (!source) return
    field_sources[field] = {
      source_id: source.source_id,
      provider: source.source_id,
      url: source.detail_url || '',
    }
  }
  assignProvenance('title', titleSource)
  assignProvenance('description', descriptionSource)
  assignProvenance('release_date', releaseSource)
  assignProvenance('duration', durationSource)
  assignProvenance('rating', ratingSource)
  assignProvenance('tags', tagsSource)
  assignProvenance('actors', actorsSource)
  assignProvenance('makers', makersSource)
  assignProvenance('publishers', publishersSource)
  assignProvenance('directors', directorsSource)
  assignProvenance('series', seriesSource)
  assignProvenance('cover', coverSource)
  assignProvenance('episode_text', episodeSource)

  return {
    source_id: MERGED_SOURCE_ID,
    title: titleSource?.title.trim() || work.title,
    detail_url: detailHost,
    raw_code: titleSource?.raw_code || work.code,
    release_date: releaseSource?.release_date || work.release_date,
    images,
    details,
    magnet_hint: 'unavailable',
    parse_status: 'resolved',
    error: null,
    details_error: null,
    image_error: null,
    magnet_error: null,
    field_sources,
    detail_provider: null,
    detail_identity_verified: false,
    description: descriptionSource?.description ?? null,
    episode_text: episodeSource?.episode_text ?? null,
  }
}

export type FieldCandidateGroup = {
  key: string
  value: MergeFieldValue
  sourceIds: string[]
}

/** Group identical field values across sources for the compare panel. */
export function groupFieldCandidates(
  sources: readonly WorkSource[],
  field: MergeFieldId,
): FieldCandidateGroup[] {
  const groups = new Map<string, FieldCandidateGroup>()
  for (const source of sources) {
    const value = getSourceFieldValue(source, field)
    if (!value) continue
    const key = fieldValueKey(value)
    const existing = groups.get(key)
    if (existing) {
      if (!existing.sourceIds.includes(source.source_id)) {
        existing.sourceIds.push(source.source_id)
      }
      continue
    }
    groups.set(key, { key, value, sourceIds: [source.source_id] })
  }
  return [...groups.values()]
}
