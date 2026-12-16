import { ArrowRight } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { StatusBadge } from '../components/ui'
import { InventoryStatus } from '../components/WorkStatus'
import { WatchLink } from '../components/WatchActions'
import { coverImageUrl } from '../lib/api'
import { forumPreparation, isForumTorrent, useForumTorrentPreparations } from '../lib/forumTorrentPreparation'
import { externalHttpUrl } from '../lib/format'
import { workOffersWebActions } from '../lib/sources'
import type { SiteSettings, WorkMagnet, WorkResult, WorkSource } from '../types'
import { sourceName, StableImage, type DownloadState, type MagnetSort, WorkMagnetList, workCover } from './WorkUi'
import { t } from '../lib/i18n'
import { siteResultMagnetKey } from './SearchResultsView'

export interface SearchResultCardProps {
  result: WorkResult
  sites: readonly SiteSettings[]
  detailHref: string
  detailState: Record<string, unknown>
  rating: { sourceId: string; value: number } | null
  downloadStates: Record<string, DownloadState>
  onDownload: (magnet: WorkMagnet) => void
  onOpenDownloads: () => void
  magnetSort?: MagnetSort
  /** Extra actions beside 查看详情, such as 从 Web 下载. */
  actions?: ReactNode
  /** Replaces the title text, e.g. with a translated title. */
  titleContent?: ReactNode
  extra?: ReactNode
  site?: WorkSource | null
  rowId?: string
}

function formatFivePointRating(value: number): string {
  return value.toFixed(2).replace(/\.?0+$/, '')
}

export function SearchResultCard({
  result,
  sites,
  detailHref,
  detailState,
  rating,
  downloadStates,
  magnetSort,
  onDownload,
  onOpenDownloads,
  actions,
  titleContent,
  extra,
  site,
  rowId = result.work_id,
}: SearchResultCardProps) {
  const forumPreparations = useForumTorrentPreparations()
  const forumRows = result.magnets.filter(isForumTorrent)
  const pendingForum = forumRows.filter((magnet) => forumPreparation(magnet, forumPreparations)?.phase !== 'ready').length
  const available = result.magnets.length - pendingForum
  const code = result.code || result.canonical_code || t('未知番号')
  const cover = workCover(result)
  const coverUrl = cover ? coverImageUrl(cover.sourceId, cover.url) : ''
  const showWebActions = !site && workOffersWebActions(result, sites)
  const siteHref = externalHttpUrl(site?.detail_url)
  const siteNote = site?.error || site?.details_error || site?.image_error
  const siteRating = site?.details?.rating
  const siteDuration = site?.details?.duration_text
    || (site?.details?.duration_minutes ? t('{count} 分钟', { count: site.details.duration_minutes }) : '')

  return (
    <article className="result-row">
      <Link data-focus-return-key={'poster:'+rowId} className="result-poster result-detail-content" to={detailHref} state={detailState} tabIndex={-1}>
        <StableImage src={coverUrl} alt={t('{code} 封面', { code })} referrerPolicy="no-referrer" />
      </Link>
      <header className="result-heading">
        <div>
          <div className="result-code-line">
            <strong><Link data-focus-return-key={'code:'+rowId} className="result-detail-content" to={detailHref} state={detailState} tabIndex={-1}>{code}</Link></strong>
            {result.code && <InventoryStatus code={result.code}/>}
            {result.sources.map((source) => (
              <StatusBadge key={source.source_id}>
                {sourceName(source.source_id, sites)}
                {source.source_id === '98tang' && source.from_collection ? ' · ' + t('采集库') : ''}
              </StatusBadge>
            ))}
          </div>
          <h3><Link data-focus-return-key={'title:'+rowId} className="result-detail-content" to={detailHref} state={detailState} tabIndex={-1}>{titleContent ?? result.title}</Link></h3>
        </div>
        <div className="result-actions">
          {showWebActions && (result.code || result.canonical_code) ? (
            <WatchLink
              code={result.code || result.canonical_code || ''}
              watch={(() => {
                const source = result.sources.find((item) => item.detail_url?.trim())
                return source?.detail_url
                  ? { source: source.source_id, url: source.detail_url }
                  : null
              })()}
            />
          ) : null}
          {actions}
          {siteHref ? <a className="button button-ghost button-small" href={siteHref} target="_blank" rel="noopener noreferrer">{t('原站详情')}</a> : null}
          <Link
            className="button button-secondary button-small result-detail-link"
            data-focus-return-key={`work:${rowId}`}
            to={detailHref}
            state={detailState}
          >
            {t('查看详情')}
            <ArrowRight aria-hidden="true" />
          </Link>
        </div>
      </header>
      <Link data-focus-return-key={'meta:'+rowId} className="result-meta result-detail-content" to={detailHref} state={detailState} tabIndex={-1}>
        <span>{result.release_date || t('日期未知')}</span>
        <span>
          {available
            ? (forumRows.length
              ? t('{count} 条可下载资源', { count: available })
              : t('{count} 条磁链', { count: available }))
              + ((result.excluded_torrents?.length || 0)
                ? t(' · {count} 条未解析', { count: result.excluded_torrents!.length })
                : '')
            : pendingForum && !result.excluded_torrents?.length ? null : (result.excluded_torrents?.length
              ? t('{count} 条未解析', { count: result.excluded_torrents.length })
              : result.sources.map((source) => source.magnet_error).find(Boolean)
                || (result.magnet_hint === 'available'
                  ? t('有种子，等待解析')
                  : result.magnet_hint === 'unavailable'
                    ? t('未标记磁链')
                    : t('磁链状态未知')))}
        </span>
        {pendingForum ? <span>{t('{count} 条种子待解析', { count: pendingForum })}</span> : null}
        {rating ? <span>{t('{value} 评分 {fivePointRating} / 5', { value: sourceName(rating.sourceId, sites), fivePointRating: formatFivePointRating(rating.value) })}</span> : null}
        {siteRating && (siteRating.text || siteRating.value != null) && !rating ? <span>{siteRating.text || siteRating.value}</span> : null}
        {siteDuration ? <span>{siteDuration}</span> : null}
        {site?.episode_text ? <span>{site.episode_text}</span> : null}
        {siteNote ? <span className="meta-warning">{siteNote}</span> : null}
        {result.release_date_conflict ? <span className="meta-warning">{t('日期有差异')}</span> : null}
        {result.actors.slice(0, 3).map((actor) => <span key={actor}>{actor}</span>)}
        {result.actors.length > 3 ? <span>{t('另 {value} 位', { value: result.actors.length - 3 })}</span> : null}
      </Link>
      {result.tags.length ? <Link className="result-tags result-detail-content" to={detailHref} state={detailState} tabIndex={-1}>{result.tags.slice(0, 6).map((tag) => <span key={tag}>{tag}</span>)}</Link> : null}
      {extra}
      <WorkMagnetList
        magnets={result.magnets}
        excludedTorrents={result.excluded_torrents || []}
        sites={sites}
        initialLimit={3}
        states={downloadStates}
        sort={magnetSort}
        workCode={result.canonical_code || result.code}
        rowKey={site ? siteResultMagnetKey : undefined}
        stateKey={site ? siteResultMagnetKey : undefined}
        forumFallbackTitle={result.sources.find((source) => source.source_id === '98tang')?.title}
        onDownload={onDownload}
        onOpenDownloads={onOpenDownloads}
      />
    </article>
  )
}
