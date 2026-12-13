import '../styles/resourceLibrary.css'

import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import { useMemo, useState } from 'react'
import { Database, RefreshCw } from 'lucide-react'

import { Button, EmptyState, PageHeader, SkeletonRows } from '../components/ui'
import { api, coverImageUrl } from '../lib/api'
import { t } from '../lib/i18n'
import {
  metaCatalogPath,
  metaFallbackWorkId,
  stashMetaSeed,
  workFromCollectTitles,
  type MetaDetailSeed,
} from '../lib/metaCatalog'
import type { ContentType } from '../lib/contentTypes'
import type { ManjuCollectTitle, SiteSettings } from '../types'
import { StableImage } from './WorkUi'

/** Empty site filter = merge same titles across sites (not a flat dump). */
const SITE_MERGE = ''

const PAGE_SIZE = 48
const MERGE_FETCH_PAGE = 200
const MERGE_FETCH_MAX = 2000

function siteDisplayName(sites: readonly SiteSettings[], siteId: string): string {
  const match = sites.find((site) => site.id === siteId)
  const name = match?.name?.trim()
  if (!name) return siteId
  return name === siteId ? name : `${name}（${siteId}）`
}

function collectionSites(sites: readonly SiteSettings[]): SiteSettings[] {
  return sites.filter((site) => site.enabled && site.capabilities.includes('collection'))
}

function contentTypeLabel(value: string): string {
  if (value === 'jav') return t('JAV')
  if (value === 'domestic') return t('国产')
  if (value === 'tv') return t('电视剧')
  return value
}

function channelLabel(kind: string): string {
  if (kind === 'ai-manju' || kind === 'manju') return t('漫剧')
  if (kind === 'ai-duanju' || kind === 'duanju') return t('短剧')
  if (kind === 'library') return t('剧库')
  if (kind === 'aiav') return t('AI换脸')
  return kind
}

function coverSrc(item: ManjuCollectTitle): string {
  if (item.cover_local_path) {
    return `/api/manju-collect/covers?id=${item.id}`
  }
  if (item.cover_url) {
    return coverImageUrl(item.site_id, item.cover_url)
  }
  return ''
}

function coverRemote(item: ManjuCollectTitle): string {
  return item.cover_url ? coverImageUrl(item.site_id, item.cover_url) : ''
}

function resourceMetaKind(item: ManjuCollectTitle): ContentType {
  if (item.content_type === 'jav' || item.content_type === 'domestic' || item.content_type === 'tv') {
    return item.content_type
  }
  return 'tv'
}

function titleMergeKey(item: ManjuCollectTitle): string {
  const kind = resourceMetaKind(item)
  const title = item.title.trim().normalize('NFKC')
  const code = item.external_id.trim()
  if (kind === 'jav') {
    const identity = (code || title).toLowerCase()
    return identity ? `jav:${identity}` : `id:${item.id}`
  }
  const identity = (title || code).toLowerCase()
  return identity ? `${kind}:${identity}` : `id:${item.id}`
}

function preferTitle(current: ManjuCollectTitle, candidate: ManjuCollectTitle): ManjuCollectTitle {
  const currentLocal = Boolean(current.cover_local_path)
  const candidateLocal = Boolean(candidate.cover_local_path)
  if (candidateLocal && !currentLocal) return candidate
  if (currentLocal && !candidateLocal) return current
  if (candidate.description.trim().length > current.description.trim().length) return candidate
  if (candidate.collected_at > current.collected_at) return candidate
  return current
}

type MergedResource = {
  key: string
  primary: ManjuCollectTitle
  siteIds: string[]
  variants: ManjuCollectTitle[]
}

function mergeTitlesByName(items: readonly ManjuCollectTitle[]): MergedResource[] {
  const groups = new Map<string, MergedResource>()
  for (const item of items) {
    const key = titleMergeKey(item)
    const existing = groups.get(key)
    if (!existing) {
      groups.set(key, {
        key,
        primary: item,
        siteIds: [item.site_id],
        variants: [item],
      })
      continue
    }
    existing.variants.push(item)
    existing.primary = preferTitle(existing.primary, item)
    if (!existing.siteIds.includes(item.site_id)) {
      existing.siteIds.push(item.site_id)
    }
  }
  return [...groups.values()].sort((left, right) => (
    right.primary.collected_at - left.primary.collected_at
    || right.primary.id - left.primary.id
  ))
}

async function fetchAllTitlesForMerge(params: {
  content_type?: string
  content_kind?: string
}): Promise<ManjuCollectTitle[]> {
  const collected: ManjuCollectTitle[] = []
  let offset = 0
  let total = Number.POSITIVE_INFINITY
  while (offset < MERGE_FETCH_MAX && collected.length < total) {
    const payload = await api.manjuCollectTitles({
      content_type: params.content_type,
      content_kind: params.content_kind,
      limit: MERGE_FETCH_PAGE,
      offset,
    })
    total = payload.total
    if (!payload.items.length) break
    collected.push(...payload.items)
    offset += payload.items.length
    if (payload.items.length < MERGE_FETCH_PAGE) break
  }
  return collected
}

function resourceDetailTarget(item: ManjuCollectTitle): {
  href: string
  seed: MetaDetailSeed
} | null {
  const kind = resourceMetaKind(item)
  const title = item.title.trim()
  const code = item.external_id.trim()
  const key = (kind === 'jav' ? (code || title) : (title || code)).trim()
  if (!key) return null
  const seed: MetaDetailSeed = {
    q: title || code || key,
  }
  if (title) seed.title = title
  if (code) seed.code = code
  if (item.episode_text.trim()) seed.episode_text = item.episode_text.trim()
  if (item.detail_url.trim()) {
    seed.detail_url = item.detail_url.trim()
    seed.source = item.site_id
  }
  return { href: metaCatalogPath(kind, key), seed }
}

function ResourceCard({
  item,
  siteIds,
  variants,
  sites,
}: {
  item: ManjuCollectTitle
  siteIds: readonly string[]
  variants: readonly ManjuCollectTitle[]
  sites: readonly SiteSettings[]
}) {
  const navigate = useNavigate()
  const [src, setSrc] = useState(() => coverSrc(item))
  const [opening, setOpening] = useState(false)
  const local = item.cover_local_path ? `/api/manju-collect/covers?id=${item.id}` : ''
  const remote = coverRemote(item)
  const detail = resourceDetailTarget(item)
  const label = item.title || item.external_id
  const siteLabels = siteIds.map((siteId) => siteDisplayName(sites, siteId))
  const snapshotItems = variants.length ? variants : [item]
  const body = (
    <>
      <div className="resource-card-cover">
        {src ? (
          <StableImage
            src={src}
            alt={label}
            loading="lazy"
            referrerPolicy="no-referrer"
            onError={() => {
              if (local && src === local && remote) {
                setSrc(remote)
                return
              }
              if (remote && src === remote && local) {
                setSrc(local)
                return
              }
              setSrc('')
            }}
          />
        ) : (
          <span className="resource-card-cover-empty" aria-hidden="true" />
        )}
      </div>
      <div className="resource-card-body">
        <h3 title={label}>{label}</h3>
        <div className="resource-card-meta">
          <span>{contentTypeLabel(item.content_type)}</span>
          <span>{channelLabel(item.content_kind)}</span>
          <span title={siteLabels.join(' · ')}>
            {siteIds.length > 1
              ? t('{count} 个站点', { count: siteIds.length })
              : siteLabels[0]}
          </span>
          {item.score ? <span>{item.score}</span> : null}
          {item.episode_text ? <span>{item.episode_text}</span> : null}
        </div>
        {siteIds.length > 1 ? (
          <div className="resource-card-sites" title={siteLabels.join(' · ')}>
            {siteLabels.map((name) => (
              <span key={name}>{name}</span>
            ))}
          </div>
        ) : null}
        {item.tags.length ? (
          <div className="resource-card-tags">
            {item.tags.slice(0, 6).map((tag) => (
              <span key={tag}>{tag}</span>
            ))}
          </div>
        ) : null}
        {item.description ? <p className="resource-card-desc">{item.description}</p> : null}
      </div>
    </>
  )

  if (!detail) {
    return <article className="resource-card">{body}</article>
  }

  const kind = resourceMetaKind(item)
  const key = (kind === 'jav'
    ? (item.external_id.trim() || item.title.trim())
    : (item.title.trim() || item.external_id.trim())).trim()

  return (
    <Link
      className="resource-card resource-card-link"
      to={detail.href}
      state={{ returnTo: '/resources', metaSeed: detail.seed }}
      aria-label={label}
      aria-busy={opening || undefined}
      onClick={(event) => {
        // Persist collect snapshot + seed before leaving so refresh/deep-link
        // can open without live site enrichment.
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
          stashMetaSeed(kind, key, detail.seed)
          void api.metaCatalogSave({
            kind,
            key,
            work: workFromCollectTitles(snapshotItems, metaFallbackWorkId(kind, key)),
            seed: detail.seed,
          }).catch(() => undefined)
          return
        }
        event.preventDefault()
        if (opening) return
        setOpening(true)
        stashMetaSeed(kind, key, detail.seed)
        const workId = metaFallbackWorkId(kind, key)
        void api.metaCatalogSave({
          kind,
          key,
          work: workFromCollectTitles(snapshotItems, workId),
          seed: detail.seed,
        }).catch(() => undefined).finally(() => {
          navigate(detail.href, {
            state: { returnTo: '/resources', metaSeed: detail.seed },
          })
        })
      }}
    >
      {body}
    </Link>
  )
}

export function ResourceLibraryPage() {
  const [contentType, setContentType] = useState('')
  const [channel, setChannel] = useState('')
  const [siteFilter, setSiteFilter] = useState(SITE_MERGE)
  const [offset, setOffset] = useState(0)
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const mergeMode = siteFilter === SITE_MERGE
  const titles = useQuery({
    queryKey: ['manju-collect-titles', 'resources', contentType, channel, siteFilter, mergeMode ? 'merge' : offset],
    queryFn: async () => {
      if (mergeMode) {
        const items = await fetchAllTitlesForMerge({
          content_type: contentType || undefined,
          content_kind: channel || undefined,
        })
        return { total: items.length, limit: items.length, offset: 0, items }
      }
      return api.manjuCollectTitles({
        content_type: contentType || undefined,
        content_kind: channel || undefined,
        site_id: siteFilter || undefined,
        limit: PAGE_SIZE,
        offset,
      })
    },
  })
  const sites = settings.data?.settings.sites ?? []
  const collectSites = useMemo(() => collectionSites(sites), [sites])

  const merged = useMemo(
    () => (mergeMode ? mergeTitlesByName(titles.data?.items ?? []) : []),
    [mergeMode, titles.data?.items],
  )
  const displayRows = useMemo(() => {
    if (mergeMode) {
      return merged.slice(offset, offset + PAGE_SIZE).map((row) => ({
        key: row.key,
        item: row.primary,
        siteIds: row.siteIds,
        variants: row.variants,
      }))
    }
    return (titles.data?.items ?? []).map((item) => ({
      key: String(item.id),
      item,
      siteIds: [item.site_id],
      variants: [item],
    }))
  }, [mergeMode, merged, offset, titles.data?.items])

  const total = mergeMode ? merged.length : (titles.data?.total ?? 0)
  const page = Math.floor(offset / PAGE_SIZE) + 1
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const typeFilters = useMemo(
    () => [
      { id: '', label: t('全部入库类型') },
      { id: 'jav', label: t('JAV') },
      { id: 'domestic', label: t('国产') },
      { id: 'tv', label: t('电视剧') },
    ],
    [],
  )
  const channelFilters = useMemo(
    () => [
      { id: '', label: t('全部频道') },
      { id: 'ai-duanju', label: t('短剧') },
      { id: 'ai-manju', label: t('漫剧') },
      { id: 'duanju', label: t('91短剧') },
      { id: 'manju', label: t('91漫剧') },
      { id: 'library', label: t('剧库') },
      { id: 'aiav', label: t('AI换脸') },
    ],
    [],
  )
  const siteFilters = useMemo(
    () => [
      { id: SITE_MERGE, label: t('合并') },
      ...collectSites.map((site) => ({
        id: site.id,
        label: site.name.trim() || site.id,
      })),
    ],
    [collectSites],
  )

  return (
    <section className="page resource-library-page">
      <PageHeader
        title={t('资源库')}
        description={t('按站点浏览采集结果；「合并」把相同名称收成一张卡片。本地封面优先。')}
        actions={(
          <>
            <Link className="button button-secondary button-small" to="/collect">
              <Database aria-hidden="true" />
              {t('采集')}
            </Link>
            <Button
              onClick={() => {
                void titles.refetch()
              }}
            >
              <RefreshCw aria-hidden="true" />
              {t('刷新')}
            </Button>
          </>
        )}
      />

      <div className="resource-filters">
        <span className="resource-filter-label">{t('站点')}</span>
        {siteFilters.map((filter) => (
          <button
            key={`site-${filter.id || 'merge'}`}
            type="button"
            className={`button button-small${siteFilter === filter.id ? ' button-primary' : ''}`}
            onClick={() => {
              setSiteFilter(filter.id)
              setOffset(0)
            }}
          >
            {filter.label}
          </button>
        ))}
      </div>
      <div className="resource-filters">
        <span className="resource-filter-label">{t('入库类型')}</span>
        {typeFilters.map((filter) => (
          <button
            key={`type-${filter.id || 'all'}`}
            type="button"
            className={`button button-small${contentType === filter.id ? ' button-primary' : ''}`}
            onClick={() => {
              setContentType(filter.id)
              setOffset(0)
            }}
          >
            {filter.label}
          </button>
        ))}
      </div>
      <div className="resource-filters">
        <span className="resource-filter-label">{t('站点频道')}</span>
        {channelFilters.map((filter) => (
          <button
            key={`channel-${filter.id || 'all'}`}
            type="button"
            className={`button button-small${channel === filter.id ? ' button-primary' : ''}`}
            onClick={() => {
              setChannel(filter.id)
              setOffset(0)
            }}
          >
            {filter.label}
          </button>
        ))}
        <span className="resource-count">{t('{count} 项', { count: total })}</span>
      </div>

      {titles.isLoading ? <SkeletonRows count={6} /> : null}
      {titles.isError ? (
        <EmptyState title={t('无法加载资源库')} description={(titles.error as Error).message} />
      ) : null}
      {!titles.isLoading && !titles.isError && !displayRows.length ? (
        <EmptyState
          title={t('资源库还是空的')}
          description={t('先到「采集」跑一轮列表采集。')}
          action={(
            <Link className="button button-primary" to="/collect">
              <Database aria-hidden="true" />
              {t('去采集')}
            </Link>
          )}
        />
      ) : null}

      {displayRows.length ? (
        <div className="resource-grid">
          {displayRows.map((row) => (
            <ResourceCard
              key={row.key}
              item={row.item}
              siteIds={row.siteIds}
              variants={row.variants}
              sites={sites}
            />
          ))}
        </div>
      ) : null}

      {total > PAGE_SIZE ? (
        <div className="resource-pagination">
          <Button
            size="small"
            disabled={offset <= 0 || titles.isFetching}
            onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}
          >
            {t('上一页')}
          </Button>
          <span>
            {page} / {pageCount}
          </span>
          <Button
            size="small"
            disabled={offset + PAGE_SIZE >= total || titles.isFetching}
            onClick={() => setOffset((value) => value + PAGE_SIZE)}
          >
            {t('下一页')}
          </Button>
        </div>
      ) : null}
    </section>
  )
}
