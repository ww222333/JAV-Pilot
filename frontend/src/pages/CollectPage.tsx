import '../styles/collect.css'

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Pause, Pencil, Play, Plus, RefreshCw, Square, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'

import { useToast } from '../components/ToastProvider'
import { Button, EmptyState, Field, PageHeader, SkeletonRows, StatusBadge, Toggle } from '../components/ui'
import { api, coverImageUrl } from '../lib/api'
import { t } from '../lib/i18n'
import type {
  ManjuCollectEpisode,
  ManjuCollectJob,
  ManjuCollectJobCreate,
  ManjuCollectTitle,
  SiteSettings,
} from '../types'
import { StableImage } from './WorkUi'

type CollectionSite = Pick<SiteSettings, 'id' | 'name' | 'content_types'>

const CONTENT_TYPE_OPTIONS = [
  { id: 'jav', label: 'JAV' },
  { id: 'domestic', label: '国产' },
  { id: 'tv', label: '电视剧' },
] as const

function channelOptionsForSite(siteId: string): Array<{ id: string; label: string }> {
  if (siteId === '98tang') {
    return [
      { id: 'cn-original', label: '国产原创' },
      { id: 'asia-uncensored', label: '亚洲无码原创' },
    ]
  }
  if (siteId === 'crdj91') {
    return [
      { id: 'duanju', label: '短剧' },
      { id: 'manju', label: '漫剧' },
    ]
  }
  if (siteId === 'huangguodrama') {
    return [{ id: 'library', label: '剧库' }]
  }
  if (siteId === 'javday-manju') {
    return [{ id: 'aiav', label: 'AI换脸' }]
  }
  return [
    { id: 'ai-duanju', label: '短剧' },
    { id: 'ai-manju', label: '漫剧' },
  ]
}

function contentTypeLabel(value: string): string {
  if (value === 'jav') return t('JAV')
  if (value === 'domestic') return t('国产')
  if (value === 'tv') return t('电视剧')
  return value || '—'
}

function channelLabel(value: string): string {
  if (value === 'cn-original') return '国产原创'
  if (value === 'asia-uncensored') return '亚洲无码原创'
  if (value === 'ai-manju') return t('漫剧（ai-manju）')
  if (value === 'manju') return t('漫剧')
  if (value === 'ai-duanju') return t('短剧（ai-duanju）')
  if (value === 'duanju') return t('短剧')
  if (value === 'library') return t('剧库')
  if (value === 'aiav') return t('AI换脸')
  return value
}

function defaultContentType(site: CollectionSite | undefined): 'jav' | 'domestic' | 'tv' {
  const first = site?.content_types?.[0]
  if (first === 'jav' || first === 'domestic' || first === 'tv') return first
  return 'tv'
}

function jobStatusTone(status: string): 'neutral' | 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'completed') return 'success'
  if (status === 'failed' || status === 'cancelled') return 'danger'
  if (status === 'paused' || status === 'pending') return 'warning'
  if (status === 'running') return 'info'
  return 'neutral'
}

function coverSourceLabel(item: ManjuCollectTitle): { label: string; tone: 'local' | 'remote' | 'both' | 'none' } {
  const local = Boolean(item.cover_local_path.trim())
  const remote = Boolean(item.cover_url.trim())
  if (local && remote) return { label: t('本地+网络'), tone: 'both' }
  if (local) return { label: t('本地'), tone: 'local' }
  if (remote) return { label: t('网络'), tone: 'remote' }
  return { label: t('无图'), tone: 'none' }
}

function CollectThumbSlot({
  src,
  label,
}: {
  src: string
  label: string
}) {
  const [failed, setFailed] = useState(false)
  if (!src) return null
  if (failed) {
    return (
      <span className="collect-thumb is-failed" title={t('封面加载失败')}>
        <span className="collect-thumb-badge">{label}</span>
      </span>
    )
  }
  return (
    <span className="collect-thumb" title={label}>
      <StableImage
        src={src}
        alt=""
        loading="lazy"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
      />
      <span className="collect-thumb-badge">{label}</span>
    </span>
  )
}

function CollectLinkCell({ href, emptyLabel }: { href: string; emptyLabel: string }) {
  const value = href.trim()
  if (!value) return <span className="collect-muted">{emptyLabel}</span>
  return (
    <a
      className="collect-link"
      href={value}
      target="_blank"
      rel="noreferrer"
      title={value}
    >
      {value}
    </a>
  )
}

function CollectTitleThumbs({ item }: { item: ManjuCollectTitle }) {
  const localSrc = item.cover_local_path.trim()
    ? `/api/manju-collect/covers?id=${item.id}`
    : ''
  const remoteSrc = item.cover_url.trim()
    ? coverImageUrl(item.site_id, item.cover_url.trim())
    : ''
  if (!localSrc && !remoteSrc) return null
  return (
    <span className="collect-thumbs">
      {localSrc ? <CollectThumbSlot src={localSrc} label={t('本地')} /> : null}
      {remoteSrc ? <CollectThumbSlot src={remoteSrc} label={t('网络')} /> : null}
    </span>
  )
}

function formatTime(value: number): string {
  if (!value) return '—'
  try {
    return new Date(value * 1000).toLocaleString()
  } catch {
    return '—'
  }
}

function collectionSites(sites: readonly SiteSettings[]): CollectionSite[] {
  return [
    ...sites.filter((site) => site.enabled && site.capabilities.includes('collection') && site.id !== '98tang'),
    { id: '98tang', name: '98堂', content_types: ['domestic', 'jav'] },
  ]
}

function siteDisplayName(sites: readonly SiteSettings[], siteId: string): string {
  if (siteId === '98tang') return '98堂'
  const match = sites.find((site) => site.id === siteId)
  const name = match?.name?.trim()
  if (!name) return siteId
  return name === siteId ? name : `${name}（${siteId}）`
}

export function CollectPage() {
  const toast = useToast()
  const queryClient = useQueryClient()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [clearOpen, setClearOpen] = useState(false)
  const [editingJob, setEditingJob] = useState<ManjuCollectJob | null>(null)
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const jobs = useQuery({
    queryKey: ['manju-collect-jobs'],
    queryFn: () => api.manjuCollectJobs(30, 0),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? []
      return items.some((job) => ['running', 'paused', 'pending'].includes(job.status))
        ? 2000
        : false
    },
  })
  const titles = useQuery({
    queryKey: ['manju-collect-titles'],
    queryFn: () => api.manjuCollectTitles({ limit: 50, offset: 0 }),
  })

  const sites = useMemo(
    () => collectionSites(settings.data?.settings.sites ?? []),
    [settings.data?.settings.sites],
  )

  async function refreshJobs() {
    await queryClient.invalidateQueries({ queryKey: ['manju-collect-jobs'] })
  }

  const actionMutation = useMutation({
    mutationFn: (
      payload:
        | { action: 'cancel' | 'pause' | 'resume'; id: string }
        | { action: 'delete'; id: string },
    ) => api.manjuCollectJobAction(payload),
    onSuccess: async (_data, variables) => {
      if (variables.action === 'delete') toast.push(t('任务已删除'), 'success')
      else if (variables.action === 'pause') toast.push(t('已暂停'), 'success')
      else if (variables.action === 'resume') toast.push(t('已继续'), 'success')
      else toast.push(t('已请求取消'), 'success')
      await refreshJobs()
      if (variables.action === 'resume') {
        await queryClient.invalidateQueries({ queryKey: ['manju-collect-titles'] })
      }
    },
    onError: (error: Error) => toast.push(error.message, 'error'),
  })

  return (
    <section className="page">
      <PageHeader
        title={t('采集')}
        description={t('采集漫剧 / 短剧列表或详情到本地库；支持随机间隔与限速暂停。')}
        actions={(
          <>
            <Button
              onClick={() => {
                void jobs.refetch()
                void titles.refetch()
              }}
            >
              <RefreshCw aria-hidden="true" />
              {t('刷新')}
            </Button>
            <Button
              onClick={() => setClearOpen(true)}
              disabled={!sites.length}
            >
              <Trash2 aria-hidden="true" />
              {t('清除入库')}
            </Button>
            <Button
              variant="primary"
              onClick={() => {
                setEditingJob(null)
                setDialogOpen(true)
              }}
              disabled={!sites.length}
            >
              <Plus aria-hidden="true" />
              {t('新建采集')}
            </Button>
          </>
        )}
      />

      {!sites.length ? (
        <EmptyState
          title={t('没有可用的采集站点')}
          description={t('请先在「站点」启用带「采集」能力的漫剧站点。')}
        />
      ) : null}

      <div className="section-toolbar compact-toolbar">
        <div>
          <h2>{t('采集任务')}</h2>
          <span>{t('{count} 项', { count: jobs.data?.total ?? 0 })}</span>
        </div>
      </div>
      {jobs.isLoading ? <SkeletonRows count={4} /> : null}
      {jobs.isError ? (
        <EmptyState title={t('无法加载任务')} description={(jobs.error as Error).message} />
      ) : null}
      {!jobs.isLoading && !jobs.isError && !(jobs.data?.items.length) ? (
        <EmptyState title={t('暂无采集任务')} description={t('点击「新建采集」开始。')} />
      ) : null}
      {jobs.data?.items.length ? (
        <div className="surface-panel">
          <table className="collect-table">
            <thead>
              <tr>
                <th>{t('时间')}</th>
                <th>{t('站点')}</th>
                <th>{t('入库类型')}</th>
                <th>{t('模式')}</th>
                <th>{t('站点频道')}</th>
                <th>{t('进度')}</th>
                <th>{t('状态')}</th>
                <th>{t('操作')}</th>
              </tr>
            </thead>
            <tbody>
              {jobs.data.items.map((job) => (
                <JobRow
                  key={job.id}
                  job={job}
                  sites={settings.data?.settings.sites ?? []}
                  busy={actionMutation.isPending}
                  onPause={() => actionMutation.mutate({ action: 'pause', id: job.id })}
                  onResume={() => actionMutation.mutate({ action: 'resume', id: job.id })}
                  onCancel={() => actionMutation.mutate({ action: 'cancel', id: job.id })}
                  onDelete={() => {
                    if (!window.confirm(t('确定删除这个采集任务？不会删除已入库条目。'))) return
                    actionMutation.mutate({ action: 'delete', id: job.id })
                  }}
                  onEdit={() => {
                    setEditingJob(job)
                    setDialogOpen(true)
                  }}
                />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <div className="section-toolbar compact-toolbar" style={{ marginTop: '1.5rem' }}>
        <div>
          <h2>{t('最近入库')}</h2>
          <span>{t('{count} 项', { count: titles.data?.total ?? 0 })}</span>
        </div>
      </div>
      {titles.isLoading ? <SkeletonRows count={4} /> : null}
      {!titles.isLoading && !(titles.data?.items.length) ? (
        <EmptyState title={t('库中还没有条目')} description={t('先跑一轮列表采集。')} />
      ) : null}
      {titles.data?.items.length ? (
        <div className="surface-panel">
          <table className="collect-table">
            <thead>
              <tr>
                <th>{t('标题')}</th>
                <th>{t('封面')}</th>
                <th>{t('网络封面')}</th>
                <th>{t('视频源')}</th>
                <th>{t('入库类型')}</th>
                <th>{t('站点频道')}</th>
                <th>{t('站点')}</th>
                <th>{t('评分')}</th>
                <th>{t('集数')}</th>
                <th>{t('采集模式')}</th>
                <th>{t('详情字段')}</th>
                <th>{t('采集时间')}</th>
              </tr>
            </thead>
            <tbody>
              {titles.data.items.map((item) => {
                const coverSource = coverSourceLabel(item)
                const hasDetail = item.detail_collected_at > 0
                return (
                <tr key={item.id}>
                  <td>
                    <div className="collect-title-cell">
                      <CollectTitleThumbs
                        key={`${item.id}:${item.cover_local_path}:${item.cover_url}`}
                        item={item}
                      />
                      <div className="collect-stack">
                        <strong>{item.title || item.external_id}</strong>
                      </div>
                    </div>
                  </td>
                  <td>
                    <span
                      className={`collect-cover-source is-${coverSource.tone}`}
                      title={
                        coverSource.tone === 'both'
                          ? t('本地封面与网络封面都可用')
                          : coverSource.tone === 'local'
                            ? t('已保存本地封面')
                            : coverSource.tone === 'remote'
                              ? t('仅有网络封面')
                              : t('没有封面')
                      }
                    >
                      {coverSource.label}
                    </span>
                  </td>
                  <td className="collect-url-cell">
                    <CollectLinkCell href={item.cover_url} emptyLabel={t('无封面地址')} />
                  </td>
                  <td className="collect-url-cell">
                    <CollectLinkCell href={item.detail_url} emptyLabel={t('无视频页')} />
                  </td>
                  <td>{contentTypeLabel(item.content_type)}</td>
                  <td>{channelLabel(item.content_kind)}</td>
                  <td title={item.site_id}>{siteDisplayName(settings.data?.settings.sites ?? [], item.site_id)}</td>
                  <td>{item.score || '—'}</td>
                  <td>
                    <CollectEpisodeCell
                      summary={item.episode_text}
                      episodes={item.episodes}
                      count={item.episode_count}
                    />
                  </td>
                  <td>
                    <span
                      className={`collect-mode-badge is-${hasDetail ? 'detail' : 'list'}`}
                      title={
                        hasDetail
                          ? t('已跑过详情采集（{time}）', { time: formatTime(item.detail_collected_at) })
                          : t('仅有列表采集字段')
                      }
                    >
                      {hasDetail ? t('详情') : t('列表')}
                    </span>
                  </td>
                  <td className="collect-detail-fields-cell">
                    <CollectDetailFieldsCell item={item} />
                  </td>
                  <td>{formatTime(item.collected_at)}</td>
                </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : null}

      <CollectDialog
        open={dialogOpen}
        sites={sites}
        editingJob={editingJob}
        onClose={() => {
          setDialogOpen(false)
          setEditingJob(null)
        }}
        onSaved={async () => {
          setDialogOpen(false)
          setEditingJob(null)
          await queryClient.invalidateQueries({ queryKey: ['manju-collect-jobs'] })
          await queryClient.invalidateQueries({ queryKey: ['manju-collect-titles'] })
        }}
      />
      <ClearCollectDialog
        open={clearOpen}
        sites={sites}
        onClose={() => setClearOpen(false)}
        onCleared={async () => {
          setClearOpen(false)
          await queryClient.invalidateQueries({ queryKey: ['manju-collect-titles'] })
        }}
      />
    </section>
  )
}

function CollectEpisodeCell({
  summary,
  episodes,
  count,
}: {
  summary?: string
  episodes?: ManjuCollectEpisode[]
  count?: number
}) {
  const rows = Array.isArray(episodes) ? episodes : []
  const label =
    (summary || '').trim()
    || (count && count > 0 ? t('更新至{count}集', { count }) : '')
    || (rows.length ? t('更新至{count}集', { count: rows.length }) : '')
  if (!label && !rows.length) return <span>—</span>
  const tip = rows.length
    ? rows
        .slice(0, 40)
        .map((item) => `E${item.ep} ${item.title || ''}`.trim())
        .join('\n')
    : undefined
  return (
    <span className="collect-episode-cell" title={tip}>
      {label || '—'}
      {rows.length > 0 ? (
        <span className="collect-muted"> · {rows.length}</span>
      ) : null}
    </span>
  )
}

function MagnetCopy({ uri, index }: { uri: string; index: number }) {
  const toast = useToast()
  const input = useRef<HTMLInputElement>(null)
  async function copy() {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(uri)
      } else {
        // LAN HTTP deployments often lack the Clipboard API.
        input.current?.select()
        if (!document.execCommand('copy')) throw new Error()
      }
      toast.push(t('磁力链接已复制'), 'success')
    } catch {
      input.current?.select()
      toast.push(t('请手动复制选中的磁力链接'), 'error')
    }
  }
  return (
    <div className="collect-magnet">
      <input ref={input} readOnly value={uri} aria-label={t('磁力链接') + ' ' + index}
        onFocus={event => event.currentTarget.select()} />
      <Button type="button" size="small" onClick={copy}>{t('复制磁力链接')}</Button>
    </div>
  )
}

function CollectDetailFieldsCell({ item }: { item: ManjuCollectTitle }) {
  if (!(item.detail_collected_at > 0)) {
    return <span className="collect-muted">{t('未采详情')}</span>
  }
  const tags = Array.isArray(item.tags) ? item.tags.filter((tag) => tag.trim()) : []
  const episodes = Array.isArray(item.episodes) ? item.episodes : []
  const description = item.description.trim()
  const views = item.views.trim()
  const magnets = item.magnets ?? []
  const hasBody = Boolean(magnets.length || description || tags.length || episodes.length || views)
  if (!hasBody) {
    return (
      <div className="collect-stack">
        <span className="collect-muted">{t('已采详情，暂无解析字段')}</span>
        <span className="collect-muted">{formatTime(item.detail_collected_at)}</span>
      </div>
    )
  }
  const episodePreview = episodes
    .slice(0, 8)
    .map((row) => `E${row.ep} ${row.title || ''}`.trim())
    .join(' · ')
  const moreEpisodes = episodes.length > 8 ? ` (+${episodes.length - 8})` : ''
  return (
    <div className="collect-detail-fields">
      {magnets.map((uri, index) => <MagnetCopy key={uri} uri={uri} index={index + 1} />)}
      {description ? (
        <p className="collect-detail-desc" title={description}>
          {description}
        </p>
      ) : null}
      {tags.length ? (
        <div className="collect-detail-tags" title={tags.join(' / ')}>
          {tags.slice(0, 8).map((tag) => (
            <span key={tag} className="collect-detail-tag">{tag}</span>
          ))}
          {tags.length > 8 ? (
            <span className="collect-muted">+{tags.length - 8}</span>
          ) : null}
        </div>
      ) : null}
      {episodes.length ? (
        <p className="collect-detail-eps" title={episodes.map((row) => `E${row.ep} ${row.title || ''}`.trim()).join('\n')}>
          {t('分集')}：{episodePreview}{moreEpisodes}
        </p>
      ) : null}
      {views ? <p className="collect-muted">{t('播放')}：{views}</p> : null}
      <p className="collect-muted">{t('详情时间')}：{formatTime(item.detail_collected_at)}</p>
    </div>
  )
}

function JobRow({
  job,
  sites,
  busy,
  onPause,
  onResume,
  onCancel,
  onDelete,
  onEdit,
}: {
  job: ManjuCollectJob
  sites: readonly SiteSettings[]
  busy: boolean
  onPause: () => void
  onResume: () => void
  onCancel: () => void
  onDelete: () => void
  onEdit: () => void
}) {
  const running = job.status === 'running'
  const pausedOrPending = job.status === 'paused' || job.status === 'pending'
  const canRestart = ['paused', 'pending', 'completed', 'failed', 'cancelled'].includes(job.status)
  const canEdit = job.status !== 'running'
  return (
    <tr>
      <td>{formatTime(job.created_at)}</td>
      <td title={job.site_id}>{siteDisplayName(sites, job.site_id)}</td>
      <td>{job.site_id === '98tang'
        ? job.channels.map(channel => channel === 'cn-original' ? '国产' : 'JAV').join(' / ')
        : contentTypeLabel(job.content_type)}</td>
      <td>{job.mode === 'detail' ? t('详情') : t('列表')}</td>
      <td>{job.channels.map((channel) => channelLabel(channel)).join(' / ')}</td>
      <td>
        <div className="collect-stack">
          <span>
            {job.progress_done}
            {job.progress_total ? ` / ${job.progress_total}` : ''}
          </span>
          {job.progress_message ? <span className="collect-muted">{job.progress_message}</span> : null}
          {job.error ? <span className="collect-muted collect-error">{job.error}</span> : null}
        </div>
      </td>
      <td><StatusBadge tone={jobStatusTone(job.status)}>{job.status}</StatusBadge></td>
      <td>
        <div className="collect-actions">
          {running ? (
            <Button size="small" onClick={onPause} disabled={busy}>
              <Pause aria-hidden="true" />
              {t('暂停')}
            </Button>
          ) : null}
          {canRestart ? (
            <Button size="small" onClick={onResume} disabled={busy}>
              <Play aria-hidden="true" />
              {pausedOrPending ? t('继续') : t('重跑')}
            </Button>
          ) : null}
          {running || pausedOrPending ? (
            <Button size="small" onClick={onCancel} disabled={busy}>
              <Square aria-hidden="true" />
              {t('取消')}
            </Button>
          ) : null}
          {canEdit ? (
            <Button size="small" onClick={onEdit} disabled={busy}>
              <Pencil aria-hidden="true" />
              {t('编辑')}
            </Button>
          ) : null}
          <Button size="small" onClick={onDelete} disabled={busy}>
            <Trash2 aria-hidden="true" />
            {t('删除')}
          </Button>
        </div>
      </td>
    </tr>
  )
}

function ClearCollectDialog({
  open,
  sites,
  onClose,
  onCleared,
}: {
  open: boolean
  sites: CollectionSite[]
  onClose: () => void
  onCleared: () => Promise<void>
}) {
  const toast = useToast()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const [siteId, setSiteId] = useState(sites[0]?.id ?? '')
  const [channels, setChannels] = useState<string[]>(
    channelOptionsForSite(sites[0]?.id ?? '').map((item) => item.id),
  )
  const channelOptions = useMemo(() => channelOptionsForSite(siteId), [siteId])

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])

  useEffect(() => {
    if (!open || !sites.length) return
    const selected = sites.find((site) => site.id === siteId) ?? sites[0]
    if (!sites.some((site) => site.id === siteId)) {
      setSiteId(selected.id)
    }
    setChannels(channelOptionsForSite(selected.id).map((item) => item.id))
  }, [open, siteId, sites])

  const clearMutation = useMutation({
    mutationFn: () =>
      api.manjuCollectTitlesAction({
        action: 'clear',
        site_id: siteId,
        channels,
      }),
    onSuccess: async (payload) => {
      toast.push(
        t('已清除 {count} 条入库', { count: payload.deleted }),
        'success',
      )
      await onCleared()
    },
    onError: (error: Error) => toast.push(error.message, 'error'),
  })

  function toggleChannel(id: string) {
    setChannels((current) => {
      if (current.includes(id)) {
        const next = current.filter((item) => item !== id)
        return next.length ? next : current
      }
      return [...current, id]
    })
  }

  return (
    <dialog
      ref={dialogRef}
      className="collect-dialog"
      onClose={onClose}
      onClick={(event) => {
        if (event.target === dialogRef.current) onClose()
      }}
    >
      <div className="collect-dialog-panel" onClick={(event) => event.stopPropagation()}>
        <header className="collect-dialog-header">
          <h2>{t('清除入库')}</h2>
          <Button size="small" onClick={onClose}>{t('关闭')}</Button>
        </header>
        <div className="site-form-grid">
          <Field label={t('站点')} className="field-span-full">
            <select
              value={siteId}
              onChange={(event) => {
                const nextId = event.target.value
                setSiteId(nextId)
                setChannels(channelOptionsForSite(nextId).map((item) => item.id))
              }}
            >
              {sites.map((site) => (
                <option key={site.id} value={site.id}>{site.name || site.id}</option>
              ))}
            </select>
          </Field>
          <Field
            label={t('站点频道')}
            className="field-span-full"
            hint={t('勾选部分频道只删这些；全选则清空该站点全部入库（含历史错误频道）。本地封面一并删除。')}
          >
            <div className="site-content-type-options" role="group">
              {channelOptions.map((option) => (
                <label key={option.id}>
                  <input
                    type="checkbox"
                    checked={channels.includes(option.id)}
                    onChange={() => toggleChannel(option.id)}
                  />
                  <span>{t(option.label)}</span>
                </label>
              ))}
            </div>
          </Field>
        </div>
        <footer className="collect-dialog-actions">
          <Button onClick={onClose}>{t('取消')}</Button>
          <Button
            variant="primary"
            disabled={clearMutation.isPending || !siteId || !channels.length}
            onClick={() => {
              const siteName = sites.find((site) => site.id === siteId)?.name || siteId
              const labels = channelOptions
                .filter((option) => channels.includes(option.id))
                .map((option) => t(option.label))
                .join('、')
              if (
                !window.confirm(
                  t('确认清除「{site}」的 {channels} 入库数据？此操作不可恢复。', {
                    site: siteName,
                    channels: labels,
                  }),
                )
              ) {
                return
              }
              clearMutation.mutate()
            }}
          >
            {t('确认清除')}
          </Button>
        </footer>
      </div>
    </dialog>
  )
}

function CollectDialog({
  open,
  sites,
  editingJob,
  onClose,
  onSaved,
}: {
  open: boolean
  sites: CollectionSite[]
  editingJob: ManjuCollectJob | null
  onClose: () => void
  onSaved: () => Promise<void>
}) {
  const toast = useToast()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const editing = editingJob !== null
  const [mode, setMode] = useState<'list' | 'detail'>('list')
  const [siteId, setSiteId] = useState(sites[0]?.id ?? '')
  const [contentType, setContentType] = useState<'jav' | 'domestic' | 'tv'>(
    defaultContentType(sites[0]),
  )
  const [channels, setChannels] = useState<string[]>(['ai-duanju', 'ai-manju'])
  const [intervalMin, setIntervalMin] = useState(1)
  const [intervalMax, setIntervalMax] = useState(3)
  const [pauseEvery, setPauseEvery] = useState(20)
  const [pauseSeconds, setPauseSeconds] = useState(30)
  const [maxPages, setMaxPages] = useState(0)
  const [saveImages, setSaveImages] = useState(false)
  const [forceDetail, setForceDetail] = useState(false)
  const channelOptions = useMemo(() => channelOptionsForSite(siteId), [siteId])

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])

  useEffect(() => {
    if (!open) return
    if (editingJob) {
      setMode(editingJob.mode === 'detail' ? 'detail' : 'list')
      setSiteId(editingJob.site_id)
      setContentType(
        editingJob.content_type === 'jav'
        || editingJob.content_type === 'domestic'
        || editingJob.content_type === 'tv'
          ? editingJob.content_type
          : 'tv',
      )
      const allowed = channelOptionsForSite(editingJob.site_id).map((item) => item.id)
      setChannels(
        editingJob.channels.length
          ? editingJob.channels.filter((item) => allowed.includes(item))
          : allowed.slice(0, 1),
      )
      setIntervalMin(editingJob.interval_min)
      setIntervalMax(editingJob.interval_max)
      setPauseEvery(editingJob.pause_every)
      setPauseSeconds(editingJob.pause_seconds)
      setMaxPages(editingJob.max_pages)
      setSaveImages(editingJob.save_images)
      setForceDetail(editingJob.force_detail)
      return
    }
    if (!sites.length) return
    const selected = sites.find((site) => site.id === siteId) ?? sites[0]
    if (!sites.some((site) => site.id === siteId)) {
      setSiteId(selected.id)
    }
    setContentType(defaultContentType(selected))
    const allowed = channelOptionsForSite(selected.id).map((item) => item.id)
    setChannels(allowed)
  }, [editingJob, open, siteId, sites])

  const createMutation = useMutation({
    mutationFn: (payload: ManjuCollectJobCreate) => api.manjuCollectCreateJob(payload),
    onSuccess: async () => {
      toast.push(t('采集任务已创建'), 'success')
      await onSaved()
    },
    onError: (error: Error) => toast.push(error.message, 'error'),
  })

  const updateMutation = useMutation({
    mutationFn: () => api.manjuCollectJobAction({
      action: 'update',
      id: editingJob?.id ?? '',
      content_type: contentType,
      channels,
      interval_min: intervalMin,
      interval_max: intervalMax,
      pause_every: pauseEvery,
      pause_seconds: pauseSeconds,
      save_images: saveImages,
      force_detail: forceDetail,
      max_pages: maxPages,
    }),
    onSuccess: async () => {
      toast.push(t('任务已更新'), 'success')
      await onSaved()
    },
    onError: (error: Error) => toast.push(error.message, 'error'),
  })

  function toggleChannel(id: string) {
    setChannels((current) => (
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id]
    ))
  }

  const saving = createMutation.isPending || updateMutation.isPending

  return (
    <dialog
      ref={dialogRef}
      className="collect-dialog"
      aria-label={editing ? t('编辑采集') : t('新建采集')}
      onClose={onClose}
    >
      <div className="collect-dialog-body">
        <header className="collect-dialog-header">
          <h2>{editing ? t('编辑采集') : t('新建采集')}</h2>
          <Button size="small" onClick={onClose}>{t('关闭')}</Button>
        </header>
        <div className="site-form-grid">
          <Field label={t('模式')}>
            <select
              value={mode}
              disabled={editing}
              onChange={(event) => setMode(event.target.value as 'list' | 'detail')}
            >
              <option value="list">{t('列表采集')}</option>
              <option value="detail">{t('详情采集')}</option>
            </select>
          </Field>
          <Field label={t('站点')}>
            <select
              value={siteId}
              disabled={editing}
              onChange={(event) => {
                const nextId = event.target.value
                setSiteId(nextId)
                setContentType(defaultContentType(sites.find((site) => site.id === nextId)))
                setChannels(channelOptionsForSite(nextId).map((item) => item.id))
              }}
            >
              {(editing
                ? [{ id: siteId, name: siteId } as SiteSettings, ...sites.filter((site) => site.id !== siteId)]
                : sites
              ).map((site) => (
                <option key={site.id} value={site.id}>{site.name || site.id}</option>
              ))}
            </select>
          </Field>
          {siteId === '98tang' ? (
            <Field label={t('入库类型')}><span>国产原创 → 国产，亚洲无码原创 → JAV</span></Field>
          ) : (
          <Field label={t('入库类型')} hint={t('与媒体库一致：JAV / 国产 / 电视剧')}>
            <select
              value={contentType}
              onChange={(event) => setContentType(event.target.value as 'jav' | 'domestic' | 'tv')}
            >
              {CONTENT_TYPE_OPTIONS.map((option) => (
                <option key={option.id} value={option.id}>{t(option.label)}</option>
              ))}
            </select>
          </Field>
          )}
          <Field label={t('站点频道')} className="field-span-full" hint={siteId === '98tang' ? '先采集列表，再采集首帖详情' : t('按站点列表路径选择；与入库类型无关')}>
            <div className="site-content-type-options" role="group">
              {channelOptions.map((option) => (
                <label key={option.id}>
                  <input
                    type="checkbox"
                    checked={channels.includes(option.id)}
                    onChange={() => toggleChannel(option.id)}
                  />
                  <span>{t(option.label)}</span>
                </label>
              ))}
            </div>
          </Field>
          <Field label={t('随机间隔最小（秒）')}>
            <input type="number" min={0} step={0.5} value={intervalMin} onChange={(event) => setIntervalMin(Number(event.target.value))} />
          </Field>
          <Field label={t('随机间隔最大（秒）')}>
            <input type="number" min={0} step={0.5} value={intervalMax} onChange={(event) => setIntervalMax(Number(event.target.value))} />
          </Field>
          <Field label={t('每 N 次请求后暂停')} hint={t('0 表示不暂停')}>
            <input type="number" min={0} value={pauseEvery} onChange={(event) => setPauseEvery(Number(event.target.value))} />
          </Field>
          <Field label={t('暂停时长（秒）')}>
            <input type="number" min={0} value={pauseSeconds} onChange={(event) => setPauseSeconds(Number(event.target.value))} />
          </Field>
          {mode === 'list' ? (
            <Field label={t('最大页数')} hint={t('0 表示跟到最后一页')}>
              <input type="number" min={0} value={maxPages} onChange={(event) => setMaxPages(Number(event.target.value))} />
            </Field>
          ) : null}
          <Field label={t('保存封面到本地')} className="field-span-full">
            <Toggle
              label={t('勾选后下载封面文件；默认只存链接')}
              checked={saveImages}
              onChange={(event) => setSaveImages(event.target.checked)}
            />
          </Field>
          {mode === 'detail' ? (
            <Field label={t('强制重采详情')} className="field-span-full">
              <Toggle
                label={t('已有详情的条目也重新抓取')}
                checked={forceDetail}
                onChange={(event) => setForceDetail(event.target.checked)}
              />
            </Field>
          ) : null}
        </div>
        <footer className="collect-dialog-actions">
          <Button onClick={onClose}>{t('取消')}</Button>
          <Button
            variant="primary"
            disabled={saving || !siteId || !channels.length}
            onClick={() => {
              if (intervalMax < intervalMin) {
                toast.push(t('最大间隔不能小于最小间隔'), 'error')
                return
              }
              if (editing) {
                updateMutation.mutate()
                return
              }
              createMutation.mutate({
                site_id: siteId,
                content_type: contentType,
                mode,
                channels,
                interval_min: intervalMin,
                interval_max: intervalMax,
                pause_every: pauseEvery,
                pause_seconds: pauseSeconds,
                save_images: saveImages,
                force_detail: forceDetail,
                max_pages: maxPages,
              })
            }}
          >
            {editing ? t('保存') : t('开始')}
          </Button>
        </footer>
      </div>
    </dialog>
  )
}
