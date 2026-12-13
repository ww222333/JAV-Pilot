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
  workFromCollectTitle,
  type MetaDetailSeed,
} from '../lib/metaCatalog'
import type { ContentType } from '../lib/contentTypes'
import type { ManjuCollectTitle, SiteSettings } from '../types'
import { StableImage } from './WorkUi'

function siteDisplayName(sites: readonly SiteSettings[], siteId: string): string {
  const match = sites.find((site) => site.id === siteId)
  const name = match?.name?.trim()
  if (!name) return siteId
  return name === siteId ? name : `${name}（${siteId}）`
}

const PAGE_SIZE = 48

function contentTypeLabel(value: string): string {
  if (value === 'jav') return t('JAV')
  if (value === 'domestic') return t('国产')
  if (value === 'tv') return t('电视剧')
  return value
}

function channelLabel(kind: string): string {
  if (kind === 'ai-manju') return t('漫剧')
  if (kind === 'ai-duanju') return t('短剧')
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
  if (item.detail_url.trim()) {
    seed.detail_url = item.detail_url.trim()
    seed.source = item.site_id
  }
  return { href: metaCatalogPath(kind, key), seed }
}

function ResourceCard({
  item,
  sites,
}: {
  item: ManjuCollectTitle
  sites: readonly SiteSettings[]
}) {
  const navigate = useNavigate()
  const [src, setSrc] = useState(() => coverSrc(item))
  const [opening, setOpening] = useState(false)
  const local = item.cover_local_path ? `/api/manju-collect/covers?id=${item.id}` : ''
  const remote = coverRemote(item)
  const detail = resourceDetailTarget(item)
  const label = item.title || item.external_id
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
          <span title={item.site_id}>{siteDisplayName(sites, item.site_id)}</span>
          {item.score ? <span>{item.score}</span> : null}
          {item.episode_text ? <span>{item.episode_text}</span> : null}
        </div>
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
            work: workFromCollectTitle(item, metaFallbackWorkId(kind, key)),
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
          work: workFromCollectTitle(item, workId),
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
  const [offset, setOffset] = useState(0)
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const titles = useQuery({
    queryKey: ['manju-collect-titles', 'resources', contentType, channel, offset],
    queryFn: () =>
      api.manjuCollectTitles({
        content_type: contentType || undefined,
        content_kind: channel || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  })
  const sites = settings.data?.settings.sites ?? []

  const total = titles.data?.total ?? 0
  const page = Math.floor(offset / PAGE_SIZE) + 1
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const items = titles.data?.items ?? []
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
    ],
    [],
  )

  return (
    <section className="page resource-library-page">
      <PageHeader
        title={t('资源库')}
        description={t('按入库类型（JAV / 国产 / 电视剧）与站点频道（短剧 / 漫剧）浏览采集结果；本地封面优先。')}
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
      {!titles.isLoading && !titles.isError && !items.length ? (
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

      {items.length ? (
        <div className="resource-grid">
          {items.map((item) => (
            <ResourceCard key={item.id} item={item} sites={sites} />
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
