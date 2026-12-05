import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight, RefreshCw, Trash2, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type MouseEvent } from 'react'
import { Link } from 'react-router-dom'

import { useToast } from '../components/ToastProvider'
import { Button, EmptyState, IconButton, InlineNotice, SkeletonRows, StatusBadge } from '../components/ui'
import { api } from '../lib/api'
import { formatBytes, formatDateTime } from '../lib/format'
import { t } from '../lib/i18n'
import type { OrganizerTransferItem, OrganizerTransferMode } from '../types'

const PAGE_SIZE = 50

type HistoryFilter = 'all' | 'success' | 'failed'

const TRANSFER_LABELS: Record<OrganizerTransferMode, string> = {
  hardlink: '硬链接',
  move: '移动',
  copy: '复制',
}

const FILTERS: ReadonlyArray<{ value: HistoryFilter; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'success', label: '成功' },
  { value: 'failed', label: '失败' },
]

function transferLabel(mode: string): string {
  return mode === 'hardlink' || mode === 'move' || mode === 'copy'
    ? t(TRANSFER_LABELS[mode])
    : mode || t('未知')
}

function detailTarget(code: string) {
  return `/meta/jav/${encodeURIComponent(code)}`
}

export function OrganizerHistoryView() {
  const toast = useToast()
  const queryClient = useQueryClient()
  const [page, setPage] = useState(0)
  const [filter, setFilter] = useState<HistoryFilter>('all')
  const [deleteId, setDeleteId] = useState<number | null>(null)
  const [clearConfirm, setClearConfirm] = useState(false)
  const confirmationTriggerRef = useRef<HTMLButtonElement | null>(null)

  const history = useQuery({
    queryKey: ['organizer-history', page, filter],
    queryFn: () => api.organizerHistory(PAGE_SIZE, page * PAGE_SIZE, filter === 'all' ? '' : filter),
    retry: false,
  })

  const pageCount = Math.max(1, Math.ceil((history.data?.count ?? 0) / PAGE_SIZE))
  const items = history.data?.items ?? []
  const total = history.data?.count ?? 0

  useEffect(() => {
    if (history.data && page >= pageCount) setPage(Math.max(0, pageCount - 1))
  }, [history.data, page, pageCount])

  const deleteRecord = useMutation({
    mutationFn: (id: number) => api.organizerHistoryAction({ action: 'delete', id }),
    onSuccess: () => {
      setDeleteId(null)
      toast.push(t('整理记录已删除'), 'success')
      void queryClient.invalidateQueries({ queryKey: ['organizer-history'] })
    },
    onError: (error) => toast.push((error as Error).message, 'error'),
  })

  const clearRecords = useMutation({
    mutationFn: () => api.organizerHistoryAction({ action: 'clear' }),
    onSuccess: (payload) => {
      setClearConfirm(false)
      toast.push(t('已清空 {count} 条整理记录', { count: payload.cleared ?? 0 }), 'success')
      void queryClient.invalidateQueries({ queryKey: ['organizer-history'] })
    },
    onError: (error) => toast.push((error as Error).message, 'error'),
  })

  const summary = useMemo(() => {
    if (!history.data) return null
    return t('整理记录：{value}', { value: total })
  }, [history.data, total])

  function closeDeleteConfirm() {
    setDeleteId(null)
    requestAnimationFrame(() => confirmationTriggerRef.current?.focus())
  }

  return (
    <section className="downloads-workspace organizer-history-workspace" aria-label={t('整理记录')}>
      <div className="section-toolbar downloads-toolbar">
        <div>
          <StatusBadge tone={history.isLoading ? 'info' : history.isError ? 'warning' : 'success'}>
            {summary || t('整理记录')}
          </StatusBadge>
        </div>
        <div className="organizer-history-toolbar-actions">
          {total > 0 ? (
            clearConfirm ? (
              <>
                <Button
                  type="button"
                  size="small"
                  variant="danger"
                  disabled={clearRecords.isPending}
                  onClick={() => clearRecords.mutate()}
                >
                  <Trash2 aria-hidden="true" />
                  {clearRecords.isPending ? t('清空中') : t('确认清空')}
                </Button>
                <Button
                  type="button"
                  size="small"
                  variant="ghost"
                  disabled={clearRecords.isPending}
                  onClick={() => setClearConfirm(false)}
                >
                  <X aria-hidden="true" />
                  {t('取消')}
                </Button>
              </>
            ) : (
              <Button type="button" size="small" variant="ghost" onClick={() => setClearConfirm(true)}>
                <Trash2 aria-hidden="true" />
                {t('清空记录')}
              </Button>
            )
          ) : null}
          <IconButton
            label={t('刷新整理记录')}
            size="small"
            onClick={() => void history.refetch()}
            disabled={history.isFetching}
          >
            <RefreshCw className={history.isFetching ? 'spin' : ''} aria-hidden="true" />
          </IconButton>
        </div>
      </div>

      <div className="section-toolbar downloads-toolbar web-download-filter-toolbar">
        <div className="segmented-control web-download-status-filter" role="group" aria-label={t('整理状态')}>
          {FILTERS.map((item) => (
            <button
              type="button"
              key={item.value}
              className={filter === item.value ? 'active' : ''}
              aria-pressed={filter === item.value}
              onClick={() => {
                setFilter(item.value)
                setPage(0)
              }}
            >
              {t(item.label)}
            </button>
          ))}
        </div>
      </div>

      {history.isLoading ? <SkeletonRows count={6} /> : null}
      {history.isError && !history.data ? (
        <EmptyState
          role="alert"
          title={t('无法加载整理记录')}
          description={(history.error as Error).message || t('请稍后重试')}
          action={(
            <Button type="button" onClick={() => void history.refetch()} disabled={history.isFetching}>
              <RefreshCw className={history.isFetching ? 'spin' : ''} aria-hidden="true" />
              {history.isFetching ? t('重试中') : t('重新加载')}
            </Button>
          )}
        />
      ) : null}
      {history.isError && history.data ? (
        <InlineNotice tone="warning" role="status">
          <span>{t('刷新失败，当前显示的是上次成功加载的记录。')}</span>
          <Button type="button" size="small" variant="ghost" onClick={() => void history.refetch()} disabled={history.isFetching}>
            <RefreshCw className={history.isFetching ? 'spin' : ''} aria-hidden="true" />
            {t('重试')}
          </Button>
        </InlineNotice>
      ) : null}
      {history.data?.ok && !items.length ? (
        <EmptyState
          role="status"
          title={filter === 'all' ? t('还没有整理记录') : t('没有匹配的整理记录')}
          description={
            filter === 'all'
              ? t('完成入库后，成功或失败的整理会出现在这里。')
              : t('调整状态筛选后重试。')
          }
        />
      ) : null}

      {items.length ? (
        <div className="organizer-history-table" role="table" aria-label={t('整理记录列表')}>
          <div className="organizer-history-table-head" role="row">
            <span role="columnheader">{t('任务')}</span>
            <span role="columnheader">{t('路径')}</span>
            <span role="columnheader">{t('模式')}</span>
            <span role="columnheader">{t('大小')}</span>
            <span role="columnheader">{t('时间')}</span>
            <span role="columnheader">{t('状态')}</span>
            <span role="columnheader">{t('操作')}</span>
          </div>
          {items.map((item) => (
            <HistoryRow
              item={item}
              deleting={deleteRecord.isPending && deleteRecord.variables === item.id}
              confirming={deleteId === item.id}
              disabled={Boolean(deleteId) || deleteRecord.isPending || clearRecords.isPending}
              onAskDelete={(event) => {
                confirmationTriggerRef.current = event.currentTarget
                setDeleteId(item.id)
              }}
              onConfirmDelete={() => deleteRecord.mutate(item.id)}
              onCancelDelete={closeDeleteConfirm}
              key={item.id}
            />
          ))}
        </div>
      ) : null}

      {total > 0 ? (
        <nav className="history-pager" aria-label={t('整理记录分页')}>
          <IconButton
            label={t('上一页')}
            size="small"
            onClick={() => setPage((value) => Math.max(0, value - 1))}
            disabled={page === 0 || history.isFetching}
          >
            <ChevronLeft aria-hidden="true" />
          </IconButton>
          <span>{t('第 {value} / {pageCount} 页，共 {total} 条', { value: page + 1, pageCount, total })}</span>
          <IconButton
            label={t('下一页')}
            size="small"
            onClick={() => setPage((value) => value + 1)}
            disabled={!history.data?.has_more || history.isFetching}
          >
            <ChevronRight aria-hidden="true" />
          </IconButton>
        </nav>
      ) : null}
    </section>
  )
}

function HistoryRow({
  item,
  deleting,
  confirming,
  disabled,
  onAskDelete,
  onConfirmDelete,
  onCancelDelete,
}: {
  item: OrganizerTransferItem
  deleting: boolean
  confirming: boolean
  disabled: boolean
  onAskDelete: (event: MouseEvent<HTMLButtonElement>) => void
  onConfirmDelete: () => void
  onCancelDelete: () => void
}) {
  const code = item.code.trim()
  const title = item.title.trim()
  const ok = item.status === 'success'

  return (
    <article className={`organizer-history-row${confirming ? ' is-confirming' : ''}`} role="row">
      <div className="organizer-history-name-cell" role="cell">
        {code ? (
          <Link to={detailTarget(code)} state={{ returnTo: '/organizer' }} aria-label={t('查看 {code} 作品详情', { code })}>
            <strong>{code}</strong>
          </Link>
        ) : (
          <strong>{title || t('未命名')}</strong>
        )}
        {title && title !== code ? <span>{title}</span> : null}
        <span className="organizer-history-channel">
          {item.channel === 'web' ? t('Web') : t('qB')}
        </span>
      </div>
      <div className="organizer-history-path-cell" role="cell">
        <span title={item.source_path || undefined}>{item.source_path || t('未知源路径')}</span>
        <strong title={item.target_path || undefined}>{item.target_path || t('未知目标路径')}</strong>
      </div>
      <div className="organizer-history-mode-cell" role="cell">
        <StatusBadge tone="info">{transferLabel(item.transfer_mode)}</StatusBadge>
      </div>
      <div className="organizer-history-size-cell" role="cell">
        {formatBytes(item.size_bytes)}
      </div>
      <div className="organizer-history-time-cell" role="cell">
        <time dateTime={item.created_at ? new Date(item.created_at * 1000).toISOString() : undefined}>
          {formatDateTime(item.created_at)}
        </time>
      </div>
      <div className="organizer-history-status-cell" role="cell">
        <StatusBadge tone={ok ? 'success' : 'danger'} title={item.error || undefined}>
          {ok ? t('成功') : t('失败')}
        </StatusBadge>
        {!ok && item.error ? <span title={item.error}>{item.error}</span> : null}
      </div>
      <div className="organizer-history-actions" role="cell">
        {confirming ? (
          <>
            <Button type="button" size="small" variant="danger" disabled={deleting} onClick={onConfirmDelete}>
              <Trash2 aria-hidden="true" />
              {deleting ? t('删除中') : t('确认删除')}
            </Button>
            <Button type="button" size="small" variant="ghost" disabled={deleting} onClick={onCancelDelete}>
              <X aria-hidden="true" />
              {t('取消')}
            </Button>
          </>
        ) : (
          <IconButton
            label={t('删除整理记录')}
            size="small"
            className="danger-icon"
            disabled={disabled}
            onClick={onAskDelete}
          >
            <Trash2 aria-hidden="true" />
          </IconButton>
        )}
      </div>
    </article>
  )
}
