import { requestJson } from './api'
import { t } from './i18n'

export interface WatchSiteSection { id: string; label: string }
export interface WatchSite {
  id: string
  name: string
  enabled: boolean
  base_url: string
  sections?: WatchSiteSection[]
  default_section?: string
}
export interface WatchEpisode {
  id: string
  name: string
}
export interface WatchEntry {
  source: string
  url: string
  code: string
  title: string
  cover: string
  preview?: string
  editions: string[]
  description?: string
  recommendations?: WatchEntry[]
  /** Multi-episode JAVDAY works; stream URLs stay server-side until resolve. */
  episodes?: WatchEpisode[]
}
export type BookmarkKind = 'detail' | 'work' | 'playback'
export type FavoriteTab = BookmarkKind | 'rss'
export interface Bookmark extends WatchEntry { id: string; kind: BookmarkKind; created_at: number }
export interface RssFavoriteDownload {
  hash: string
  name: string
  stage: string
  state: string
  progress: number
  dlspeed: number
  eta: number
  complete: boolean
}
export interface RssFavoriteItem {
  id: string
  source: string
  source_name: string
  title: string
  code: string
  info_hash: string
  size: number | null
  seeders: number | null
  published_at: number
  published: string
  in_library: boolean
  download: RssFavoriteDownload | null
}
export interface RssFavoritePayload {
  items: RssFavoriteItem[]
  errors: Array<{ source: string; source_name: string; error: string }>
  site_count: number
  count: number
  error?: string
}
export interface Playback { session: string; media_url: string; media_kind: string; height: number | null; expires_in: number }
export interface WatchCatalog { items: WatchEntry[]; has_more: boolean; source: string; page: number; section?: string }

export const bookmarkLabels: Record<BookmarkKind, string> = { detail: t('资料页'), work: t('站点作品'), playback: t('播放链接') }
export const favoriteTabLabels: Record<FavoriteTab, string> = { ...bookmarkLabels, rss: t('RSS收藏') }
export const bookmarkActionLabels: Record<BookmarkKind, string> = { detail: t('收藏资料页'), work: t('收藏站点作品'), playback: t('收藏播放链接') }
export function editionLabel(value: string) {
  const labels: Record<string, string> = { '原片': t('原片'), '中文字幕': t('中文字幕'), '无码流出': t('无码流出'), '无码': t('无码'), '英文字幕': t('英文字幕') }
  return labels[value] ?? value
}

const MANJU_DOWNLOAD_PREFIX: Record<string, string> = {
  crdj91: 'CRDJ',
  huangguoai: 'HGAI',
  aihuangdou: 'AHD',
}

const MANJU_DETAIL_PATH: Record<string, RegExp> = {
  crdj91: /^\/(?:duanju|manju)\/(\d+)(?:-[^/]+)?\/?$/i,
  huangguoai: /^\/video\/(\d+)\/?$/i,
  aihuangdou: /^\/drama\/(\d+)\/?$/i,
}

export function isManjuWatchSource(source: string): boolean {
  return source in MANJU_DOWNLOAD_PREFIX
}

export function manjuVideoIdFromUrl(source: string, url: string): string | null {
  const pattern = MANJU_DETAIL_PATH[source]
  if (!pattern) return null
  try {
    const path = new URL(url).pathname
    const match = pattern.exec(path)
    return match?.[1] ?? null
  } catch {
    return null
  }
}

/** Manju download identity: drama title plus optional episode (`高三爱情故事-E3`). */
export function manjuEpisodeDownloadCode(
  title: string,
  episodeOneBased: number,
  episodeCount = 1,
): string | null {
  const base = title.trim().replace(/\s+/g, ' ').slice(0, 60)
  if (!base) return null
  if (episodeCount <= 1) return base
  const episode = Math.max(1, Math.min(Math.trunc(episodeOneBased) || 1, 120))
  return `${base}-E${episode}`
}

export function watchHref(
  entry: Pick<WatchEntry, 'source' | 'url'>,
  play = false,
  query = '',
  episodeIndex = 0,
): string {
  const params = new URLSearchParams({ source: entry.source, url: entry.url })
  if (play) params.set('play', '1')
  if (query) params.set('q', query)
  if (episodeIndex > 0) params.set('episode', String(episodeIndex))
  return `${play ? '/player' : '/watch'}?${params}`
}

export const watching = {
  recommendations: (source: string, url: string, signal?: AbortSignal) => requestJson<{items: WatchEntry[]}>(
    `/api/watch/recommendations?${new URLSearchParams({ source, url })}`, { signal, timeoutMs: 45_000 },
  ),
  sites: () => requestJson<{ sites: WatchSite[] }>('/api/watch/sites'),
  catalog: (source: string, q: string, page: number, signal?: AbortSignal, section = '') => {
    const params = new URLSearchParams({ source, q, page: String(page) })
    if (section) params.set('section', section)
    return requestJson<WatchCatalog>(`/api/watch/catalog?${params}`, { signal, timeoutMs: 65_000 })
  },
  detail: (source: string, url: string, signal?: AbortSignal) => requestJson<WatchEntry>(
    `/api/watch/detail?${new URLSearchParams({ source, url })}`, { signal, timeoutMs: 65_000 },
  ),
  resolve: (entry: WatchEntry, episode = 0, signal?: AbortSignal) => requestJson<Playback>('/api/watch/resolve', {
    method: 'POST',
    body: JSON.stringify({ source: entry.source, url: entry.url, episode }),
    timeoutMs: 85_000,
    signal,
  }),
  close: (session: string) => requestJson('/api/watch/close', { method: 'POST', body: JSON.stringify({ session }) }),
  bookmarks: () => requestJson<{ items: Bookmark[] }>('/api/bookmarks'),
  rssFavorites: (signal?: AbortSignal) => requestJson<RssFavoritePayload>('/api/bookmarks/rss', { signal, timeoutMs: 90_000 }),
  save: (entry: WatchEntry, kind: BookmarkKind) => requestJson<{ id: string }>('/api/bookmarks/action', {
    method: 'POST', body: JSON.stringify({ ...entry, kind, action: 'save' }),
  }),
  remove: (id: string) => requestJson('/api/bookmarks/action', { method: 'POST', body: JSON.stringify({ id, action: 'remove' }) }),
}
