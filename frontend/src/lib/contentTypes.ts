export const CONTENT_TYPES = ['jav', 'domestic', 'tv'] as const

export type ContentType = (typeof CONTENT_TYPES)[number]

export const CONTENT_TYPE_OPTIONS: ReadonlyArray<{ value: ContentType; label: string }> = [
  { value: 'jav', label: 'JAV' },
  { value: 'domestic', label: '国产' },
  { value: 'tv', label: '电视剧' },
]

export const DEFAULT_CONTENT_TYPE: ContentType = 'jav'

export function normalizeContentTypes(value: unknown, fallback: readonly ContentType[] = [DEFAULT_CONTENT_TYPE]): ContentType[] {
  const raw = Array.isArray(value)
    ? value
    : typeof value === 'string'
      ? value.split(',').map((item) => item.trim())
      : []
  const ordered: ContentType[] = []
  for (const item of raw) {
    const clean = String(item || '').trim().toLowerCase()
    if ((CONTENT_TYPES as readonly string[]).includes(clean) && !ordered.includes(clean as ContentType)) {
      ordered.push(clean as ContentType)
    }
  }
  return ordered.length ? ordered : [...fallback]
}

export function siteMatchesContentTypes(
  siteTypes: unknown,
  selected: readonly ContentType[],
): boolean {
  if (!selected.length) return false
  const have = new Set(normalizeContentTypes(siteTypes))
  return selected.some((item) => have.has(item))
}
