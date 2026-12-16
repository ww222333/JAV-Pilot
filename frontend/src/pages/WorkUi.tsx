import { Check, Download, ImageOff, LoaderCircle, RotateCcw } from 'lucide-react'
import { type ImgHTMLAttributes, useEffect, useMemo, useRef, useState } from 'react'

import { CopyTextButton } from '../components/CopyTextButton'
import { useToast } from '../components/ToastProvider'
import { Button, StatusBadge } from '../components/ui'
import { api } from '../lib/api'
import { formatBytes } from '../lib/format'
import { useForumTorrentVideos } from '../lib/forumTorrentVideo'
import { forumPreparation, forumTorrentKey, isForumTorrent, parseForumTorrent, useForumTorrentPreparations } from '../lib/forumTorrentPreparation'
import { MERGED_SOURCE_ID } from '../lib/sourceMerge'
import type { DownloadRequest, DownloadResult, ExcludedTorrent, MagnetProbeItem, MagnetSelectionItem, SiteSettings, WorkImage, WorkMagnet, WorkResult } from '../types'
import { t, tc } from '../lib/i18n'

export type DownloadState = 'adding' | 'added' | 'error'

export type MagnetSort =
  | 'discovered'
  | 'seeders_desc'
  | 'size_desc'
  | 'size_asc'
  | 'private_first'

const MAGNET_SORT_STORAGE_KEY = 'jav-pilot-magnet-sort'
export const MAGNET_SORT_OPTIONS: { value: MagnetSort; label: string }[] = [
  { value: 'discovered', label: t('发现顺序') },
  { value: 'seeders_desc', label: t('做种数（高到低）') },
  { value: 'size_desc', label: t('文件大小（大到小）') },
  { value: 'size_asc', label: t('文件大小（小到大）') },
  { value: 'private_first', label: t('私有站优先') },
]

export function loadMagnetSort(): MagnetSort {
  try {
    const value = globalThis.localStorage?.getItem(MAGNET_SORT_STORAGE_KEY)
    if (MAGNET_SORT_OPTIONS.some((option) => option.value === value)) {
      return value as MagnetSort
    }
  } catch {
    /* Storage is optional. */
  }
  return 'discovered'
}

export function rememberMagnetSort(value: MagnetSort) {
  try {
    globalThis.localStorage?.setItem(MAGNET_SORT_STORAGE_KEY, value)
  } catch {
    /* Storage is optional. */
  }
}

export function MagnetSortSelect({
  value,
  onChange,
  className,
  showLabel = true,
}: {
  value: MagnetSort
  onChange: (value: MagnetSort) => void
  className?: string
  showLabel?: boolean
}) {
  const select = (
    <select
      value={value}
      aria-label={t('种子排序')}
      onChange={(event) => {
        const next = event.target.value as MagnetSort
        if (!MAGNET_SORT_OPTIONS.some((option) => option.value === next)) return
        onChange(next)
        rememberMagnetSort(next)
      }}
    >
      {MAGNET_SORT_OPTIONS.map((option) => (
        <option key={option.value} value={option.value}>{option.label}</option>
      ))}
    </select>
  )
  if (!showLabel) {
    return className ? <div className={className}>{select}</div> : select
  }
  return (
    <label className={className ? `work-magnet-sort ${className}` : 'work-magnet-sort'}>
      <span>{t('种子排序')}</span>
      {select}
    </label>
  )
}

function magnetReportedSeeders(magnet: WorkMagnet): number {
  let best = -1
  for (const source of magnet.source_refs) {
    if (typeof source.reported_seeders === 'number' && source.reported_seeders > best) {
      best = source.reported_seeders
    }
  }
  return best
}

function magnetSortSize(magnet: WorkMagnet): number {
  if (typeof magnet.size_bytes === 'number' && magnet.size_bytes > 0) return magnet.size_bytes
  for (const source of magnet.source_refs) {
    if (typeof source.reported_size_bytes === 'number' && source.reported_size_bytes > 0) {
      return source.reported_size_bytes
    }
  }
  return -1
}

function sortWorkMagnets(
  magnets: readonly WorkMagnet[],
  sort: MagnetSort,
  sites: readonly SiteSettings[],
  waiting: (magnet: WorkMagnet) => boolean,
): WorkMagnet[] {
  if (magnets.length < 2) return [...magnets]
  return magnets
    .map((magnet, index) => ({ magnet, index }))
    .sort((left, right) => {
      const unverified = Number(waiting(left.magnet)) - Number(waiting(right.magnet))
      if (unverified || sort === 'discovered') return unverified || left.index - right.index
      if (sort === 'seeders_desc') {
        const delta = magnetReportedSeeders(right.magnet) - magnetReportedSeeders(left.magnet)
        return delta || left.index - right.index
      }
      if (sort === 'size_desc' || sort === 'size_asc') {
        const leftSize = magnetSortSize(left.magnet)
        const rightSize = magnetSortSize(right.magnet)
        if (leftSize < 0 && rightSize < 0) return left.index - right.index
        if (leftSize < 0) return 1
        if (rightSize < 0) return -1
        const delta = sort === 'size_desc' ? rightSize - leftSize : leftSize - rightSize
        return delta || left.index - right.index
      }
      const leftPrivate = isPrivateTorrentMagnet(left.magnet, sites) ? 0 : 1
      const rightPrivate = isPrivateTorrentMagnet(right.magnet, sites) ? 0 : 1
      if (leftPrivate !== rightPrivate) return leftPrivate - rightPrivate
      const delta = magnetReportedSeeders(right.magnet) - magnetReportedSeeders(left.magnet)
      return delta || left.index - right.index
    })
    .map(({ magnet }) => magnet)
}

export interface CanonicalMagnetAction {
  primary: WorkMagnet['source_refs'][number] | null
  trackers: string[]
  uri: string
}

function trackerParams(uri: string): string[] {
  try {
    const parsed = new URL(uri)
    return parsed.protocol === 'magnet:' ? parsed.searchParams.getAll('tr') : []
  } catch {
    return []
  }
}

function queryParamName(segment: string): string {
  const separator = segment.indexOf('=')
  const encoded = separator < 0 ? segment : segment.slice(0, separator)
  try {
    return decodeURIComponent(encoded.replace(/\+/g, ' ')).toLowerCase()
  } catch {
    return encoded.toLowerCase()
  }
}

function replaceTrackers(uri: string, trackers: readonly string[]): string {
  if (!uri || !trackers.length) return uri
  const fragmentIndex = uri.indexOf('#')
  const fragment = fragmentIndex < 0 ? '' : uri.slice(fragmentIndex)
  const withoutFragment = fragmentIndex < 0 ? uri : uri.slice(0, fragmentIndex)
  const queryIndex = withoutFragment.indexOf('?')
  const base = queryIndex < 0 ? withoutFragment : withoutFragment.slice(0, queryIndex)
  const rawQuery = queryIndex < 0 ? '' : withoutFragment.slice(queryIndex + 1)
  const preserved = rawQuery
    .split('&')
    .filter((segment) => segment && queryParamName(segment) !== 'tr')
  const merged = [...preserved, ...trackers.map((tracker) => `tr=${encodeURIComponent(tracker)}`)]
  return `${base}?${merged.join('&')}${fragment}`
}

export function canonicalMagnetAction(magnet: WorkMagnet): CanonicalMagnetAction {
  const primary = magnet.source_refs[0] ?? null
  if (!primary) return { primary: null, trackers: [], uri: '' }
  const trackers: string[] = []
  const seen = new Set<string>()
  const append = (value: string) => {
    const tracker = value.trim()
    if (!tracker || seen.has(tracker)) return
    seen.add(tracker)
    trackers.push(tracker)
  }
  magnet.source_refs.forEach((source) => {
    trackerParams(source.uri).forEach(append)
    source.trackers.forEach(append)
  })
  return { primary, trackers, uri: replaceTrackers(primary.uri, trackers) }
}

/** A forum file and a public magnet can share a hash, but not a download action. */
export function downloadRowKey(magnet: WorkMagnet): string {
  const ref = magnet.source_refs.find((source) => source.source_id === '98tang')
  return ref ? '98tang:' + ref.uri : magnet.info_hash
}

/** PT and forum files are internal download handles, not shareable magnet links. */
export function isPrivateTorrentMagnet(
  magnet: WorkMagnet,
  sites: readonly SiteSettings[] = [],
): boolean {
  const privateSiteIds = new Set(
    sites.filter((site) => site.parser_profile === 'torznab-private').map((site) => site.id),
  )
  return magnet.source_refs.some((source) => {
    if (privateSiteIds.has(source.source_id)) return true
    try {
      const parsed = new URL(source.uri)
      return parsed.protocol === 'magnet:' && parsed.searchParams.has('x.ptlisting')
    } catch {
      return /(?:^|[?&])x\.ptlisting=/i.test(source.uri)
    }
  })
}

/** The qBittorrent request for one magnet of a work, or null when the magnet has no usable source. */
export function magnetDownloadRequest(
  work: WorkResult,
  magnet: WorkMagnet,
  libraryId = '',
  contentType: '' | 'jav' | 'domestic' | 'tv' = '',
): DownloadRequest | null {
  const action = canonicalMagnetAction(magnet)
  const source = action.primary
  if (!source || !action.uri || (isForumTorrent(magnet) && forumPreparation(magnet)?.phase !== 'ready')) return null
  return {
    magnet: action.uri,
    name: magnet.display_name || source.display_name || work.code || work.title,
    category: '',
    save_path: '',
    tags: '',
    library_id: libraryId || undefined,
    content_type: contentType || undefined,
    auto_organize: true,
    result: work,
    magnet_info: {
      uri: action.uri,
      info_hash: magnet.info_hash,
      display_name: magnet.display_name || source.display_name,
      trackers: action.trackers,
      exact_length: magnet.size_is_exact === true ? magnet.size_bytes : null,
      params: {},
      source_id: source.source_id,
    },
  }
}

export function magnetDownloadAddedMessage(added: DownloadResult, work: WorkResult): { text: string; tone: 'success' | 'info' } {
  const rule = added.organize?.name ? t('，规则：{name}', { name: added.organize.name }) : ''
  const metadataNotice = added.metadata_warning ? t('；自动元数据登记失败，完成后请手动补全') : ''
  return {
    text: t('已添加 {value}{rule}{metadataNotice}', { value: added.display_name || work.code, rule, metadataNotice }),
    tone: added.metadata_warning ? 'info' : 'success',
  }
}

export function sourceName(sourceId: string, sites: readonly SiteSettings[]): string {
  if (sourceId === MERGED_SOURCE_ID) return t('合并')
  return sites.find((site) => site.id === sourceId)?.name || sourceId
}

export function workCover(work: WorkResult, preferOriginal = false): { url: string; sourceId: string } | null {
  if (work.cover && !isVideoAssetUrl(work.cover.url) && !isVideoAssetUrl(work.cover.thumbnail_url)) {
    return { url: preferOriginal ? work.cover.url : work.cover.thumbnail_url || work.cover.url, sourceId: work.cover.source_id }
  }
  for (const source of work.sources) {
    const cover = source.images.find((image) => image.kind === 'cover' && !isVideoAssetUrl(image.url) && !isVideoAssetUrl(image.thumbnail_url))
    if (cover) return { url: preferOriginal ? cover.url : cover.thumbnail_url || cover.url, sourceId: source.source_id }
  }
  return null
}

export function isVideoAssetUrl(value: string | null | undefined): boolean {
  const candidate = value?.trim()
  if (!candidate) return false
  if (candidate.toLowerCase().startsWith('data:video/')) return true
  try {
    const pathname = new URL(candidate, 'https://image.invalid').pathname.toLowerCase()
    return /\.(?:avi|flv|m3u8|mkv|mov|mp4|webm|wmv)$/.test(pathname)
  } catch {
    return /\.(?:avi|flv|m3u8|mkv|mov|mp4|webm|wmv)(?:$|[?#])/i.test(candidate)
  }
}

function imageIdentity(value: string): string {
  const candidate = value.trim()
  try {
    const parsed = new URL(candidate)
    parsed.hash = ''
    return parsed.href
  } catch {
    return candidate
  }
}

export function uniqueSampleImages(images: readonly WorkImage[]): WorkImage[] {
  const seen = new Set<string>()
  return images.filter((image) => {
    if (image.kind !== 'sample' || !image.url.trim() || isVideoAssetUrl(image.url) || isVideoAssetUrl(image.thumbnail_url)) return false
    const identities = [image.url, image.thumbnail_url]
      .filter((value): value is string => Boolean(value?.trim()))
      .map(imageIdentity)
    if (identities.some((identity) => seen.has(identity))) return false
    identities.forEach((identity) => seen.add(identity))
    return true
  })
}

/** Site galleries prefer samples; covers fill in when a source has no sample album. */
export function sourceGalleryImages(images: readonly WorkImage[]): WorkImage[] {
  const samples = uniqueSampleImages(images)
  if (samples.length) return samples
  const seen = new Set<string>()
  return images.filter((image) => {
    if (image.kind !== 'cover' || !image.url.trim() || isVideoAssetUrl(image.url) || isVideoAssetUrl(image.thumbnail_url)) {
      return false
    }
    const identity = imageIdentity(image.url)
    if (seen.has(identity)) return false
    seen.add(identity)
    return true
  })
}

export function StableImage({
  src,
  alt,
  className = '',
  emptyLabel = t('暂无图片'),
  retryToken = 0,
  onLoad,
  onError,
  ...props
}: ImgHTMLAttributes<HTMLImageElement> & {
  src: string
  alt: string
  emptyLabel?: string
  retryToken?: string | number
}) {
  const retryTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const [state, setState] = useState<{
    attempt: number
    phase: 'loading' | 'waiting' | 'failed'
    src: string
    retryToken: string | number
  }>(() => ({ attempt: 0, phase: 'loading', src, retryToken }))
  const currentState = state.src === src && state.retryToken === retryToken
    ? state
    : { attempt: 0, phase: 'loading' as const, src, retryToken }

  useEffect(() => {
    if (retryTimer.current !== null) {
      clearTimeout(retryTimer.current)
      retryTimer.current = null
    }
    setState((current) => (
      current.src === src
      && current.retryToken === retryToken
      && current.attempt === 0
      && current.phase === 'loading'
        ? current
        : { attempt: 0, phase: 'loading', src, retryToken }
    ))
    return () => {
      if (retryTimer.current !== null) {
        clearTimeout(retryTimer.current)
        retryTimer.current = null
      }
    }
  }, [retryToken, src])

  if (!src || currentState.phase !== 'loading') {
    const waiting = currentState.phase === 'waiting'
    return (
      <div
        className={`stable-image-placeholder ${className}`.trim()}
        role="img"
        aria-label={!src ? t('{alt}不可用', { alt }) : waiting ? t('{alt}重新加载中', { alt }) : t('{alt}加载失败', { alt })}
      >
        <ImageOff aria-hidden="true" />
        <span>{!src ? emptyLabel : waiting ? t('重新加载中') : t('加载失败')}</span>
      </div>
    )
  }

  return (
    <img
      key={`${currentState.src}:${String(currentState.retryToken)}:${currentState.attempt}`}
      src={currentState.src}
      alt={alt}
      className={className}
      loading="lazy"
      decoding="async"
      {...props}
      onLoad={(event) => {
        if (retryTimer.current !== null) {
          clearTimeout(retryTimer.current)
          retryTimer.current = null
        }
        onLoad?.(event)
      }}
      onError={(event) => {
        const retryDelays = [400, 1_200] as const
        const retryDelay = retryDelays[currentState.attempt]
        if (retryDelay !== undefined) {
          const failedAttempt = currentState.attempt
          const failedSource = currentState.src
          const failedRetryToken = currentState.retryToken
          setState({
            attempt: failedAttempt,
            phase: 'waiting',
            src: failedSource,
            retryToken: failedRetryToken,
          })
          retryTimer.current = setTimeout(() => {
            retryTimer.current = null
            setState((latest) => (
              latest.src === failedSource
              && latest.retryToken === failedRetryToken
              && latest.attempt === failedAttempt
              && latest.phase === 'waiting'
                ? {
                    attempt: failedAttempt + 1,
                    phase: 'loading',
                    src: failedSource,
                    retryToken: failedRetryToken,
                  }
                : latest
            ))
          }, retryDelay)
          return
        }
        setState({ ...currentState, phase: 'failed' })
        onError?.(event)
      }}
    />
  )
}

const NO_EXCLUDED_TORRENTS: readonly ExcludedTorrent[] = []

export function WorkMagnetList({
  magnets,
  excludedTorrents = NO_EXCLUDED_TORRENTS,
  sites,
  initialLimit,
  states,
  onDownload,
  onOpenDownloads,
  probeItems,
  selectionItems,
  sort,
  workCode,
  onPtListingResolved,
  rowKey = downloadRowKey,
  stateKey,
  forumFallbackTitle,
}: {
  magnets: WorkMagnet[]
  excludedTorrents?: readonly ExcludedTorrent[]
  sites: readonly SiteSettings[]
  initialLimit?: number
  states: Record<string, DownloadState>
  onDownload: (magnet: WorkMagnet) => void
  onOpenDownloads: () => void
  probeItems?: Record<string, MagnetProbeItem>
  selectionItems?: Record<string, MagnetSelectionItem>
  /** When set by the page toolbar, hide the per-list sort row. */
  sort?: MagnetSort
  /** Catalog code used to re-fetch a failed private Torznab listing. */
  workCode?: string | null
  /** Called when a retry recovers a downloadable magnet. */
  onPtListingResolved?: (magnet: WorkMagnet, listing: ExcludedTorrent) => void
  rowKey?: (magnet: WorkMagnet) => string
  stateKey?: (magnet: WorkMagnet) => string
  forumFallbackTitle?: string
}) {
  const toast = useToast()
  const forumVideos = useForumTorrentVideos()
  const forumPreparations = useForumTorrentPreparations()
  const [expanded, setExpanded] = useState(false)
  const [excludedOpen, setExcludedOpen] = useState(false)
  const [localSort, setLocalSort] = useState<MagnetSort>(() => loadMagnetSort())
  const [retryingKey, setRetryingKey] = useState<string | null>(null)
  const [resolvedMagnets, setResolvedMagnets] = useState<Record<string, WorkMagnet>>({})
  const [reasonOverrides, setReasonOverrides] = useState<Record<string, string>>({})
  const magnetSort = sort ?? localSort
  const cleanWorkCode = String(workCode || '').trim()

  useEffect(() => {
    setResolvedMagnets({})
    setReasonOverrides({})
    setRetryingKey(null)
  }, [magnets, excludedTorrents, cleanWorkCode])

  const displayExcluded = useMemo(() => {
    return excludedTorrents
      .filter((item) => {
        const key = `${item.source_id}:${item.listing_id || ''}`
        return !(item.listing_id && resolvedMagnets[key])
      })
      .map((item) => {
        const key = `${item.source_id}:${item.listing_id || ''}`
        const reason = reasonOverrides[key]
        return reason ? { ...item, reason } : item
      })
  }, [excludedTorrents, reasonOverrides, resolvedMagnets])

  const displayMagnets = useMemo(() => {
    const rows = new Map<string, WorkMagnet>()
    for (const magnet of magnets) rows.set(rowKey(magnet), magnet)
    for (const magnet of Object.values(resolvedMagnets)) {
      const key = rowKey(magnet)
      if (!rows.has(key)) rows.set(key, magnet)
    }
    return [...rows.values()]
  }, [magnets, resolvedMagnets, rowKey])

  const ordered = useMemo(
    () => sortWorkMagnets(displayMagnets, magnetSort, sites, (magnet) =>
      isForumTorrent(magnet) && forumPreparation(magnet, forumPreparations)?.phase !== 'ready'),
    [magnetSort, displayMagnets, sites, forumPreparations],
  )
  const visible = initialLimit && !expanded ? ordered.slice(0, initialLimit) : ordered

  async function retryExcluded(item: ExcludedTorrent) {
    const listingId = String(item.listing_id || '').trim()
    const key = `${item.source_id}:${listingId}`
    if (!cleanWorkCode) {
      toast.push(t('缺少番号，无法重新解析'), 'error')
      return
    }
    if (!listingId) {
      toast.push(t('缺少种子编号，无法重新解析'), 'error')
      return
    }
    if (retryingKey) return
    setRetryingKey(key)
    try {
      const result = await api.retryPtListing({
        source_id: item.source_id,
        code: cleanWorkCode,
        listing_id: listingId,
      })
      if (result.ok && result.magnet) {
        setResolvedMagnets((current) => ({ ...current, [key]: result.magnet as WorkMagnet }))
        setReasonOverrides((current) => {
          const next = { ...current }
          delete next[key]
          return next
        })
        onPtListingResolved?.(result.magnet as WorkMagnet, item)
        toast.push(t('重新解析成功，已加入可下载列表'), 'success')
        setExcludedOpen(true)
        return
      }
      const nextReason = String(result.error || result.excluded?.reason || t('重新解析失败')).trim()
      setReasonOverrides((current) => ({ ...current, [key]: nextReason }))
      toast.push(nextReason || t('重新解析失败'), 'info')
    } catch (error) {
      toast.push((error as Error).message || t('重新解析失败'), 'error')
    } finally {
      setRetryingKey((current) => (current === key ? null : current))
    }
  }

  if (!displayMagnets.length && !displayExcluded.length) {
    return <div className="magnet-empty">{t('暂未发现磁链')}</div>
  }

  return (
    <div className="work-magnet-list">
      {sort == null && displayMagnets.length > 1 ? (
        <div className="work-magnet-toolbar">
          <MagnetSortSelect value={localSort} onChange={setLocalSort} />
        </div>
      ) : null}
      {!displayMagnets.length ? <div className="magnet-empty">{t('暂无可下载磁链')}</div> : null}
      {visible.map((magnet) => {
        const action = canonicalMagnetAction(magnet)
        const primary = action.primary
        const state = states[(stateKey ?? downloadRowKey)(magnet)]
        const badges = Array.from(new Set(magnet.source_refs.flatMap((source) => source.badges)))
        const sourceIds = Array.from(new Set(magnet.source_refs.map((source) => source.source_id)))
        const probe = probeItems?.[magnet.info_hash]
        const selection = selectionItems?.[magnet.info_hash]
        const privateListing = isPrivateTorrentMagnet(magnet, sites)
        const forumFile = isForumTorrent(magnet)
        const forumSource = sourceIds.includes("98tang")
        const preparation = forumPreparation(magnet, forumPreparations)
        const forumReady = preparation?.phase === 'ready'
        const video = forumFile
          ? (forumReady ? preparation.video : undefined) ?? forumVideos.get(magnet.info_hash) ?? primary?.torrent_video
          : undefined
        const forumName = [primary?.attachment_name, forumFallbackTitle].map((value) => value?.trim())
          .find((value) => value && !/^(?:[0-9a-f]{40}|[a-z2-7]{32})(?:[.]torrent)?$/i.test(value))
        const name = forumFile
          ? video?.name || forumName || t('种子名称未知')
          : magnet.display_name || primary?.display_name || (forumSource ? forumName : undefined) || magnet.info_hash
        const accessibleName = forumFile ? name : magnet.display_name || primary?.display_name || magnet.info_hash.slice(0, 12)
        const postSize = forumSource && (!magnet.size_bytes || magnet.size_is_exact === false)
          ? primary?.post_size_bytes
          : undefined
        const packageSize = postSize && postSize > 0
          ? t('约 {value} · 帖子标注', { value: formatBytes(postSize) })
          : magnet.size_bytes
            ? (magnet.size_is_exact === false ? t('约 ') : '') + formatBytes(magnet.size_bytes)
            : primary?.reported_size_text || ''
        const copyUri = forumFile ? primary?.posted_magnet : (privateListing ? '' : action.uri)
        const downloadLabel = privateListing && !forumFile ? tc('按钮', 'PT 下载') : tc('按钮', 'BT 下载')
        return (
          <div className="work-magnet-row" key={rowKey(magnet)}>
            <div className="work-magnet-main">
              <strong title={name}>{name}</strong>
              <div className="work-magnet-meta">
                <span>{video ? t('最大视频 · {value}', { value: formatBytes(video.size_bytes) }) : packageSize || t('大小未知')}</span>
                {video && packageSize ? <span>{t('整包 {value}', { value: packageSize })}</span> : null}
                {!privateListing && action.trackers.length ? <span>{t('{count} 个 Tracker', { count: action.trackers.length })}</span> : null}
                {sourceIds.map((sourceId) => <StatusBadge key={sourceId}>{sourceName(sourceId, sites)}</StatusBadge>)}
                {magnet.source_refs.filter((source) => source.reported_seeders != null).map((source) => (
                  <span key={`${source.source_id}:activity`} title={t('索引站报告，非 qB 实测；观测时间：{value}', { value: source.reported_at ?? t('未知') })}>
                    {t('{value} 报告 {reported_seeders} 做种', { value: sourceName(source.source_id, sites), reported_seeders: source.reported_seeders })}
                    {source.reported_leechers != null ? t(' / {reported_leechers} 下载', { reported_leechers: source.reported_leechers }) : ''}
                  </span>
                ))}
                {badges.map((badge) => (
                  <StatusBadge
                    tone={badge.startsWith('发布 ') ? 'neutral' : 'info'}
                    key={badge}
                    title={badge.startsWith('发布 ') ? t('索引站报告的种子发布时间') : undefined}
                  >
                    {badge}
                  </StatusBadge>
                ))}
                {privateListing ? <StatusBadge tone="info">{forumFile ? t('帖子种子附件') : t('私有种子文件')}</StatusBadge> : null}
                {forumFile ? (
                  <StatusBadge tone={forumReady ? 'success' : preparation?.phase === 'error' ? 'warning' : 'neutral'}>
                    {forumReady ? t('种子已解析') : preparation?.phase === 'error' ? t('种子解析失败') : preparation?.phase === 'loading' ? t('正在解析') : t('种子待解析')}
                  </StatusBadge>
                ) : null}
                {preparation?.phase === 'error' ? <span className="meta-warning" role="status">{preparation.error}</span> : null}
                {probe ? (
                  <StatusBadge tone={probe.seed_status === 'available' ? 'success' : probe.seed_status === 'none_observed' ? 'warning' : 'neutral'}>
                    {probe.seed_status === 'available'
                      ? t('{value} 个做种', { value: Math.max(0, probe.seeders ?? 0, probe.connected_seeders ?? 0) || 1 })
                      : probe.seed_status === 'none_observed'
                        ? t('暂未发现做种')
                        : t('观察不充分')}
                  </StatusBadge>
                ) : null}
                {probe?.origin === 'preexisting' ? <StatusBadge tone="info">{t('qB 已存在')}</StatusBadge> : null}
                {selection?.quality_label ? <StatusBadge tone="info">{t('画质 {quality_label}', { quality_label: selection.quality_label })}</StatusBadge> : null}
                {selection && ((selection.seeders ?? 0) > 0 || (selection.connected_seeders ?? 0) > 0) ? (
                  <StatusBadge tone="success">
                    {t('{value} 个做种', { value: Math.max(selection.seeders ?? 0, selection.connected_seeders ?? 0) })}
                  </StatusBadge>
                ) : null}
                {selection && (selection.download_speed ?? 0) > 0 ? (
                  <StatusBadge tone="neutral">{formatBytes(selection.download_speed ?? 0, true)}</StatusBadge>
                ) : null}
                {selection?.selected ? <StatusBadge tone="success">{t('智能选中')}</StatusBadge> : null}
              </div>
            </div>
            <div className="work-magnet-actions">
              {copyUri ? (
                <CopyTextButton
                  text={copyUri}
                  label={t('复制磁链：{accessibleName}', { accessibleName })}
                  buttonText={forumFile ? t('复制磁链') : undefined}
                />
              ) : null}
              {forumFile && !forumReady && state !== 'added' ? (
                <Button type="button" size="small" variant="secondary"
                  disabled={!forumTorrentKey(magnet) || preparation?.phase === 'loading'}
                  onClick={() => void parseForumTorrent(magnet)}>
                  {preparation?.phase === 'loading' ? t('正在解析') : t('解析种子')}
                </Button>
              ) : <Button
                type="button"
                size="small"
                variant={state === 'added' ? 'secondary' : 'primary'}
                disabled={!action.uri || state === 'adding'}
                onClick={state === 'added' ? onOpenDownloads : () => onDownload(magnet)}
                aria-label={t('{value}：{accessibleName}', { value: state === 'adding' ? t('正在添加') : state === 'added' ? t('查看任务') : downloadLabel, accessibleName })}
              >
                {state === 'adding' ? <LoaderCircle className="spin" aria-hidden="true" /> : state === 'added' ? <Check aria-hidden="true" /> : <Download aria-hidden="true" />}
                {state === 'adding' ? t('添加中') : state === 'added' ? t('查看任务') : downloadLabel}
              </Button>}
            </div>
          </div>
        )
      })}
      {initialLimit && displayMagnets.length > initialLimit ? (
        <Button type="button" variant="ghost" size="small" className="magnet-expand" onClick={() => setExpanded((value) => !value)}>
          {displayMagnets.some(isForumTorrent)
            ? (expanded ? t('收起资源') : t('展开全部 {count} 条资源', { count: displayMagnets.length }))
            : (expanded ? t('收起磁链') : t('展开全部 {count} 条磁链', { count: displayMagnets.length }))}
        </Button>
      ) : null}
      {displayExcluded.length ? (
        <div className="work-magnet-excluded">
          <Button
            type="button"
            variant="ghost"
            size="small"
            className="magnet-expand"
            aria-expanded={excludedOpen}
            onClick={() => setExcludedOpen((value) => !value)}
          >
            {excludedOpen
              ? t('收起未解析条目')
              : t('折叠显示 {count} 条未解析/已排除的 PT 结果', { count: displayExcluded.length })}
          </Button>
          {excludedOpen ? (
            <div className="work-magnet-excluded-list">
              {displayExcluded.map((item, index) => (
                <div
                  className="work-magnet-row work-magnet-row-excluded"
                  key={`${item.source_id}:${item.listing_id || item.title}:${index}`}
                >
                  <div className="work-magnet-main">
                    <strong title={item.title}>{item.title}</strong>
                    <div className="work-magnet-meta">
                      <span>
                        {item.size_bytes ? formatBytes(item.size_bytes) : t('大小未知')}
                      </span>
                      <StatusBadge>{sourceName(item.source_id, sites)}</StatusBadge>
                      {item.published_at ? (
                        <StatusBadge tone="neutral" title={t('索引站报告的种子发布时间')}>
                          {t('发布 {value}', { value: item.published_at })}
                        </StatusBadge>
                      ) : null}
                      {item.seeders != null ? (
                        <span>
                          {t('{value} 报告 {reported_seeders} 做种', {
                            value: sourceName(item.source_id, sites),
                            reported_seeders: item.seeders,
                          })}
                          {item.leechers != null
                            ? t(' / {reported_leechers} 下载', { reported_leechers: item.leechers })
                            : ''}
                        </span>
                      ) : null}
                      {item.listing_id ? <StatusBadge tone="info">{t('种子 #{id}', { id: item.listing_id })}</StatusBadge> : null}
                      <StatusBadge tone="warning">{item.reason}</StatusBadge>
                    </div>
                  </div>
                  <div className="work-magnet-actions">
                    {item.listing_id && cleanWorkCode ? (
                      <Button
                        type="button"
                        size="small"
                        variant="secondary"
                        disabled={retryingKey === `${item.source_id}:${item.listing_id}`}
                        onClick={() => void retryExcluded(item)}
                        aria-label={t('重新解析：{accessibleName}', { accessibleName: item.title || item.listing_id })}
                      >
                        {retryingKey === `${item.source_id}:${item.listing_id}`
                          ? <LoaderCircle className="spin" aria-hidden="true" />
                          : <RotateCcw aria-hidden="true" />}
                        {retryingKey === `${item.source_id}:${item.listing_id}` ? t('解析中') : t('重新解析')}
                      </Button>
                    ) : (
                      <StatusBadge tone="warning">{t('不可下载')}</StatusBadge>
                    )}
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
