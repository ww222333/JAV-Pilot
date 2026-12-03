import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Bookmark as BookmarkIcon, Download, Play, RefreshCw, Search, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

import { useToast } from '../components/ToastProvider'
import { Button, EmptyState, InlineNotice, PageHeader, SkeletonRows, StatusBadge } from '../components/ui'
import { favoriteTabLabels, editionLabel, watching, watchHref, type Bookmark, type FavoriteTab, type RssFavoriteItem } from '../lib/watching'
import { t } from '../lib/i18n'
import { StableImage } from './WorkUi'
import { requestJson, coverImageUrl } from '../lib/api'
import { LocalPlaybackLink } from '../components/WatchActions'
import { useSelection, SelectionTools, SelectionCheck, RemoveSelection } from '../components/SelectionTools'

const BOOKMARK_TABS = Object.keys(favoriteTabLabels) as FavoriteTab[]

export function FavoritesPage() {
  const [kind, setKind] = useState<FavoriteTab | ''>('')
  const [query, setQuery] = useState('')
  const client = useQueryClient()
  const selection = useSelection(`${kind}:${query}`)
  const toast = useToast()
  const bookmarks = useQuery({ queryKey: ['bookmarks'], queryFn: watching.bookmarks })
  const rss = useQuery({
    queryKey: ['bookmark-rss'],
    queryFn: ({ signal }) => watching.rssFavorites(signal),
    enabled: kind === 'rss' || !kind,
    refetchInterval: kind === 'rss' ? 15_000 : false,
  })
  const remove = useMutation({
    mutationFn: watching.remove,
    onSuccess: () => void client.invalidateQueries({ queryKey: ['bookmarks'] }),
    onError: (error: Error) => toast.push(error.message, 'error'),
  })
  const items = bookmarks.data?.items ?? []
  const rssItems = rss.data?.items ?? []
  const bulk = useMutation({ mutationFn: (ids: string[]) => requestJson('/api/bookmarks/action', { method: 'POST', body: JSON.stringify({ action: 'remove', ids }) }), onSuccess: () => { selection.finish(); void client.invalidateQueries({ queryKey: ['bookmarks'] }) }, onError: (error: Error) => toast.push(error.message, 'error') })
  const filteredBookmarks = items.filter(item => (!kind || item.kind === kind) && `${item.title} ${item.code} ${item.source} ${item.editions.join(' ')}`.toLowerCase().includes(query.toLowerCase()))
  const filteredRss = rssItems.filter(item => `${item.title} ${item.code} ${item.source_name} ${item.source}`.toLowerCase().includes(query.toLowerCase()))
  const showingRss = kind === 'rss'
  const totalCount = items.length + rssItems.length

  return <div className="page watch-page">
    <PageHeader title={t('收藏')} description={t('资料页用于查看信息，站点作品进入作品页，播放链接直接开始解析播放。RSS收藏列出已启用且配置了RSS的站点订阅。')}
      actions={<Link className="button button-secondary button-small" to="/watch"><Play aria-hidden="true" />{t('在线观看')}</Link>} />
    <div className="watch-favorite-tools">
      <nav className="watch-source-tabs" aria-label={t('收藏类型')}>
        <Button type="button" aria-pressed={!kind} variant={!kind ? 'primary' : 'ghost'} onClick={() => setKind('')}>{t('全部收藏')} <span>{totalCount}</span></Button>
        {BOOKMARK_TABS.map(value => {
          const count = value === 'rss' ? rssItems.length : items.filter(item => item.kind === value).length
          return <Button key={value} type="button" variant={kind === value ? 'primary' : 'ghost'} aria-pressed={kind === value}
            onClick={() => setKind(value)}>{favoriteTabLabels[value]} <span>{count}</span></Button>
        })}
      </nav>
      <label className="watch-filter"><Search aria-hidden="true" /><span className="sr-only">{t('筛选收藏')}</span><input value={query} onChange={event => setQuery(event.target.value)} placeholder={t('筛选收藏')} /></label>
    </div>
    {showingRss ? null : <SelectionTools selection={selection} ids={filteredBookmarks.map(item => item.id)} busy={bulk.isPending}><RemoveSelection count={selection.selected.size} busy={bulk.isPending} onRemove={() => bulk.mutate([...selection.selected])} /></SelectionTools>}
    {showingRss ? <RssFavoritesPanel
      loading={rss.isPending}
      error={rss.isError ? rss.error.message : rss.data?.error}
      siteErrors={rss.data?.errors ?? []}
      items={filteredRss}
      total={rssItems.length}
      siteCount={rss.data?.site_count ?? 0}
      onRetry={() => void rss.refetch()}
      refreshing={rss.isFetching}
    /> : <>
      {bookmarks.isPending ? <SkeletonRows /> : bookmarks.isError ? <InlineNotice tone="danger" role="alert">{bookmarks.error.message}
        <Button type="button" onClick={() => void bookmarks.refetch()}>{t('重试')}</Button></InlineNotice>
        : !filteredBookmarks.length && !(!kind && filteredRss.length) ? <EmptyState title={items.length ? t('没有符合条件的收藏') : t('还没有收藏')}
          description={items.length ? t('尝试其他关键词或收藏类型。') : t('在作品详情页收藏资料，或在在线观看中保存作品与播放入口。也可查看 RSS 收藏。')}
          action={<Link className="button button-primary" to="/watch"><BookmarkIcon aria-hidden="true" />{t('浏览在线观看')}</Link>} />
          : filteredBookmarks.length ? <div className="watch-entry-list">{filteredBookmarks.map(item => <div key={item.id} className={selection.managing ? 'selection-row' : undefined}><SelectionCheck selection={selection} id={item.id} name={item.title} disabled={bulk.isPending} /><FavoriteRow item={item} removing={remove.isPending && remove.variables === item.id} onRemove={() => remove.mutate(item.id)} /></div>)}</div> : null}
      {!kind && filteredRss.length ? <div className="watch-rss-inline">
        <h2 className="watch-section-title">{t('RSS收藏')} <span>{filteredRss.length}</span></h2>
        <div className="watch-entry-list">{filteredRss.map(item => <RssFavoriteRow key={item.id} item={item} />)}</div>
      </div> : null}
    </>}
  </div>
}

function FavoriteRow({ item, removing, onRemove }: { item: Bookmark; removing: boolean; onRemove: () => void }) {
  const destination = item.kind === 'detail' ? item.url : watchHref(item, item.kind === 'playback')
  return <article className="watch-entry">
    <Link className="watch-entry-cover" to={destination} tabIndex={-1} aria-hidden="true"><StableImage src={coverImageUrl(item.source, item.cover)} alt="" loading="lazy" referrerPolicy="no-referrer" /></Link>
    <div className="watch-entry-body"><div className="watch-inline-actions"><strong>{item.code}</strong><StatusBadge tone={item.kind === 'playback' ? 'info' : 'neutral'}>{favoriteTabLabels[item.kind]}</StatusBadge>
      {item.editions.map(edition => <StatusBadge key={edition}>{editionLabel(edition)}</StatusBadge>)}</div>
      <h3><Link to={destination}>{item.title}</Link></h3>
      <span className="watch-help">{item.source || t('作品资料')} · {new Date(item.created_at * 1000).toLocaleDateString()}</span>
    </div>
    <div className="watch-entry-actions"><Link className={`button button-small ${item.kind === 'playback' ? 'button-primary' : 'button-secondary'}`} to={destination}>
      {item.kind === 'playback' ? <Play aria-hidden="true" /> : <ArrowRight aria-hidden="true" />}{item.kind === 'playback' ? t('直接播放') : item.kind === 'detail' ? t('查看资料') : t('进入作品')}</Link>
      <LocalPlaybackLink code={item.code} />
      <Button type="button" size="small" variant="ghost" onClick={onRemove} disabled={removing} aria-label={t('取消收藏 {title}', { title: item.title })}><Trash2 aria-hidden="true" />{t('取消收藏')}</Button></div>
  </article>
}

function RssFavoritesPanel({
  loading,
  error,
  siteErrors,
  items,
  total,
  siteCount,
  onRetry,
  refreshing,
}: {
  loading: boolean
  error?: string
  siteErrors: Array<{ source: string; source_name: string; error: string }>
  items: RssFavoriteItem[]
  total: number
  siteCount: number
  onRetry: () => void
  refreshing: boolean
}) {
  if (loading) return <SkeletonRows />
  return <div className="watch-rss-panel">
    <div className="watch-inline-actions" style={{ marginBottom: '0.75rem' }}>
      <span className="watch-help">{t('已启用并配置 RSS 的站点：{count}', { count: siteCount })}</span>
      <Button type="button" size="small" variant="ghost" onClick={onRetry} disabled={refreshing}><RefreshCw aria-hidden="true" />{t('刷新')}</Button>
    </div>
    {error ? <InlineNotice tone="danger" role="alert">{error} <Button type="button" onClick={onRetry}>{t('重试')}</Button></InlineNotice> : null}
    {siteErrors.map(entry => <InlineNotice key={entry.source} tone="warning">{entry.source_name}: {entry.error}</InlineNotice>)}
    {!items.length ? <EmptyState title={total ? t('没有符合条件的收藏') : t('暂无 RSS 收藏')}
      description={siteCount ? t('对应站点的 RSS 暂无条目，或尚未匹配筛选条件。') : t('请先在站点设置中启用站点并填写 RSS 地址。')}
      action={<Link className="button button-secondary" to="/sites">{t('打开站点设置')}</Link>} />
      : <div className="watch-entry-list">{items.map(item => <RssFavoriteRow key={item.id} item={item} />)}</div>}
  </div>
}

function RssFavoriteRow({ item }: { item: RssFavoriteItem }) {
  const destination = item.code
    ? `/meta/jav/${encodeURIComponent(item.code)}?code=${encodeURIComponent(item.code)}&work_id=${encodeURIComponent(`code:${item.code}`)}`
    : '/downloads'
  const download = item.download
  const progressLabel = download
    ? download.complete || download.stage === 'completed'
      ? t('下载完成')
      : `${t('下载中')} ${Math.round((download.progress || 0) * 100)}%`
    : null
  return <article className="watch-entry">
    <div className="watch-entry-cover" aria-hidden="true"><div className="watch-entry-cover-fallback"><Download aria-hidden="true" /></div></div>
    <div className="watch-entry-body">
      <div className="watch-inline-actions">
        {item.code ? <strong>{item.code}</strong> : null}
        <StatusBadge tone="info">{t('RSS收藏')}</StatusBadge>
        {item.in_library ? <StatusBadge tone="success">{t('媒体库已有')}</StatusBadge> : null}
        {progressLabel ? <StatusBadge tone={download?.complete || download?.stage === 'completed' ? 'success' : 'info'}>{progressLabel}</StatusBadge> : null}
      </div>
      <h3><Link to={destination}>{item.title}</Link></h3>
      <span className="watch-help">
        {item.source_name || item.source}
        {item.published_at ? ` · ${new Date(item.published_at * 1000).toLocaleString()}` : item.published ? ` · ${item.published}` : ''}
        {typeof item.seeders === 'number' ? ` · ${t('{value} 个做种', { value: item.seeders })}` : ''}
        {typeof item.size === 'number' && item.size > 0 ? ` · ${formatBytes(item.size)}` : ''}
      </span>
      {download && !(download.complete || download.stage === 'completed') ? (
        <progress className="watch-rss-progress" max={1} value={download.progress || 0} aria-label={t('下载进度')} />
      ) : null}
    </div>
    <div className="watch-entry-actions">
      {item.code ? <Link className="button button-small button-secondary" to={destination}><ArrowRight aria-hidden="true" />{t('查看资料')}</Link> : null}
      {item.code ? <LocalPlaybackLink code={item.code} /> : null}
      <Link className="button button-small button-primary" to="/downloads"><Download aria-hidden="true" />{t('下载队列')}</Link>
    </div>
  </article>
}

function formatBytes(value: number): string {
  if (value < 1024) return `${value} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let size = value
  let index = -1
  do {
    size /= 1024
    index += 1
  } while (size >= 1024 && index < units.length - 1)
  return `${size.toFixed(size >= 10 || index === 0 ? 0 : 1)} ${units[index]}`
}
