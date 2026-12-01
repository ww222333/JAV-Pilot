import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Eraser, RefreshCw, ScrollText } from 'lucide-react'
import { useMemo, useState } from 'react'

import { useToast } from '../components/ToastProvider'
import { Button, EmptyState, Field, InlineNotice, SkeletonRows, StatusBadge } from '../components/ui'
import { api } from '../lib/api'
import { formatDateTime } from '../lib/format'
import { t } from '../lib/i18n'
import type { DiagnosticLogEntry, DiagnosticLogLevel } from '../types'

const levelLabels: Record<DiagnosticLogLevel, string> = {
  debug: t('调试'),
  info: t('信息'),
  warning: t('警告'),
  error: t('错误'),
}

const componentLabels: Record<string, string> = {
  search: t('搜索'),
  magnet: t('磁链'),
  source: t('资料源'),
  system: t('系统'),
}

const eventLabels: Record<string, string> = {
  magnet_error: t('磁链解析失败'),
  source_error: t('资料源错误'),
  details_error: t('详情解析失败'),
  image_error: t('封面解析失败'),
  source_search_failed: t('资料源搜索失败'),
}

function levelTone(level: DiagnosticLogLevel): 'neutral' | 'warning' | 'danger' | 'info' {
  if (level === 'error') return 'danger'
  if (level === 'warning') return 'warning'
  if (level === 'info') return 'info'
  return 'neutral'
}

export function DiagnosticLogPanel({ active }: { active: boolean }) {
  const toast = useToast()
  const queryClient = useQueryClient()
  const [level, setLevel] = useState<'all' | DiagnosticLogLevel>('all')
  const [component, setComponent] = useState<'all' | 'search' | 'magnet' | 'source' | 'system'>('all')
  const [query, setQuery] = useState('')

  const logs = useQuery({
    queryKey: ['diagnostic-logs', level, component, query],
    queryFn: () =>
      api.diagnosticLogs({
        limit: 150,
        level: level === 'all' ? undefined : level,
        component: component === 'all' ? undefined : component,
        q: query.trim() || undefined,
      }),
    enabled: active,
    retry: false,
    refetchInterval: active ? 8_000 : false,
  })

  const clearLogs = useMutation({
    mutationFn: () => api.clearDiagnosticLogs(),
    onSuccess: (payload) => {
      toast.push(t('已清空 {count} 条日志', { count: payload.removed }), 'success')
      void queryClient.invalidateQueries({ queryKey: ['diagnostic-logs'] })
    },
    onError: (error) => {
      toast.push(error instanceof Error ? error.message : t('清空日志失败'), 'error')
    },
  })

  const entries = logs.data?.entries ?? []
  const stats = logs.data?.stats
  const summary = useMemo(() => {
    if (!stats) return ''
    return t('共 {total} 条（容量 {capacity}），错误 {errors}，警告 {warnings}', {
      total: stats.total,
      capacity: stats.capacity,
      errors: stats.by_level.error,
      warnings: stats.by_level.warning,
    })
  }, [stats])

  return (
    <div className="diagnostic-log-panel">
      <div className="diagnostic-log-header">
        <div>
          <ScrollText aria-hidden="true" />
          <div>
            <h3>{t('搜索诊断日志')}</h3>
            <span>{t('查看最近搜索与磁链解析问题（进程内保留，重启后清空）')}</span>
          </div>
        </div>
        <div className="diagnostic-log-actions">
          <Button
            type="button"
            size="small"
            variant="secondary"
            disabled={logs.isFetching}
            onClick={() => void logs.refetch()}
          >
            <RefreshCw className={logs.isFetching ? 'spin' : ''} aria-hidden="true" />
            {t('刷新日志')}
          </Button>
          <Button
            type="button"
            size="small"
            variant="ghost"
            disabled={clearLogs.isPending || !entries.length}
            onClick={() => clearLogs.mutate()}
          >
            <Eraser aria-hidden="true" />
            {t('清空日志')}
          </Button>
        </div>
      </div>

      <div className="diagnostic-log-filters">
        <Field label={t('级别')}>
          <select value={level} onChange={(event) => setLevel(event.target.value as typeof level)}>
            <option value="all">{t('全部级别')}</option>
            <option value="error">{t('错误')}</option>
            <option value="warning">{t('警告')}</option>
            <option value="info">{t('信息')}</option>
          </select>
        </Field>
        <Field label={t('类别')}>
          <select
            value={component}
            onChange={(event) => setComponent(event.target.value as typeof component)}
          >
            <option value="all">{t('全部类别')}</option>
            <option value="magnet">{t('磁链')}</option>
            <option value="search">{t('搜索')}</option>
            <option value="source">{t('资料源')}</option>
            <option value="system">{t('系统')}</option>
          </select>
        </Field>
        <Field label={t('关键词')}>
          <input
            type="search"
            value={query}
            placeholder={t('番号、站点或错误关键词')}
            onChange={(event) => setQuery(event.target.value)}
          />
        </Field>
      </div>

      {summary ? <p className="diagnostic-log-summary">{summary}</p> : null}
      {logs.isError ? (
        <InlineNotice tone="danger">
          {(logs.error as Error).message || t('暂时无法读取诊断日志')}
        </InlineNotice>
      ) : null}

      {logs.isLoading ? (
        <SkeletonRows count={4} />
      ) : !entries.length ? (
        <EmptyState
          title={t('暂无诊断日志')}
          description={t('先搜索一部作品；若磁链解析失败，原因会记录在这里。')}
        />
      ) : (
        <ul className="diagnostic-log-list">
          {entries.map((entry) => (
            <DiagnosticLogRow key={entry.id} entry={entry} />
          ))}
        </ul>
      )}
    </div>
  )
}

function DiagnosticLogRow({ entry }: { entry: DiagnosticLogEntry }) {
  return (
    <li className={`diagnostic-log-row is-${entry.level}`}>
      <div className="diagnostic-log-row-meta">
        <StatusBadge tone={levelTone(entry.level)}>{levelLabels[entry.level]}</StatusBadge>
        <span>{componentLabels[entry.component] || entry.component}</span>
        <span>{eventLabels[entry.event] || entry.event}</span>
        <time dateTime={new Date(entry.timestamp * 1000).toISOString()}>
          {formatDateTime(entry.timestamp)}
        </time>
      </div>
      <p className="diagnostic-log-message">{entry.message}</p>
      <div className="diagnostic-log-row-facts">
        {entry.code ? <span>{entry.code}</span> : null}
        {entry.source_id ? <span>{entry.source_id}</span> : null}
        {entry.detail ? <span>{entry.detail}</span> : null}
      </div>
    </li>
  )
}
