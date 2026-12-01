import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Download, ScanSearch, X } from 'lucide-react'
import { type FormEvent, useMemo, useState } from 'react'

import { LibrarySelect, useSelectedLibraryId } from '../components/LibrarySelect'
import { useToast } from '../components/ToastProvider'
import { Button, InlineNotice, StatusBadge } from '../components/ui'
import { api } from '../lib/api'
import { formatBytes } from '../lib/format'
import { t } from '../lib/i18n'

type PtPreviewItem = Awaited<ReturnType<typeof api.previewPtImport>>['items'][number]
type PtImportResult = Awaited<ReturnType<typeof api.submitPtImport>>

export function PtImportTool({
  downloaderOnline,
  downloaderChecking,
}: {
  downloaderOnline: boolean
  downloaderChecking: boolean
}) {
  const toast = useToast()
  const queryClient = useQueryClient()
  const { libraryId, setLibraryId } = useSelectedLibraryId()
  const [input, setInput] = useState('')
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof api.previewPtImport>> | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [lastResult, setLastResult] = useState<PtImportResult | null>(null)

  const previewImport = useMutation({
    mutationFn: (normalizedInput: string) => api.previewPtImport(normalizedInput),
    onSuccess: (payload) => {
      setPreview(payload)
      setLastResult(null)
      setSelected(new Set(payload.items.filter((item) => item.status === 'ready').map((item) => item.url)))
      if (!payload.count) {
        toast.push(payload.error || t('未解析到可下载的 PT 种子'), 'error')
      }
    },
    onError: (error) => toast.push((error as Error).message, 'error'),
  })

  const submitImport = useMutation({
    mutationFn: (items: Array<{ url: string; info_hash?: string }>) => api.submitPtImport(items, libraryId),
    onSuccess: (payload) => {
      setLastResult(payload)
      setPreview(null)
      setSelected(new Set())
      if (payload.added > 0) void queryClient.invalidateQueries({ queryKey: ['downloads'] })
      if (payload.ok) {
        toast.push(t('已添加 {count} 个 PT 任务', { count: payload.added }), 'success')
        setInput('')
      } else if (payload.added > 0) {
        toast.push(t('部分添加成功：{added} 成功，{failed} 失败', { added: payload.added, failed: payload.failed }), 'info')
      } else {
        toast.push(payload.error || t('PT 链接导入失败'), 'error')
      }
    },
    onError: (error) => toast.push((error as Error).message, 'error'),
  })

  const busy = previewImport.isPending || submitImport.isPending
  const readyItems = useMemo(
    () => preview?.items.filter((item): item is PtPreviewItem & { status: 'ready' } => item.status === 'ready') ?? [],
    [preview],
  )
  const failedItems = useMemo(
    () => preview?.items.filter((item) => item.status === 'failed') ?? [],
    [preview],
  )
  const selectedCount = readyItems.filter((item) => selected.has(item.url)).length
  const canSubmit = Boolean(selectedCount && downloaderOnline && !busy)

  function updateInput(value: string) {
    setInput(value)
    setPreview(null)
    setSelected(new Set())
    setLastResult(null)
    previewImport.reset()
    submitImport.reset()
  }

  function onPreview(event: FormEvent) {
    event.preventDefault()
    const normalizedInput = input.trim()
    if (!normalizedInput || busy) return
    setInput(normalizedInput)
    setPreview(null)
    setLastResult(null)
    previewImport.mutate(normalizedInput)
  }

  function toggleUrl(url: string) {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(url)) next.delete(url)
      else next.add(url)
      return next
    })
  }

  function selectAllReady(checked: boolean) {
    setSelected(checked ? new Set(readyItems.map((item) => item.url)) : new Set())
  }

  function submitSelected() {
    if (!canSubmit) return
    const items = readyItems
      .filter((item) => selected.has(item.url) && item.info_hash)
      .map((item) => ({ url: item.url, info_hash: item.info_hash }))
    if (!items.length) return
    submitImport.mutate(items)
  }

  return (
    <section className="torrent-import-tool" aria-label={t('PT 下载导入')}>
      <p className="watch-help">
        {t('请粘贴收藏 RSS 整链（带 sign），不要单独打开 enclosure 的 dlv2 链接（会过期）。先解析预览，勾选后再确认加入 qB；任务打上 jav-pilot-pt 标签。')}
      </p>
      {!downloaderOnline && !downloaderChecking ? (
        <InlineNotice tone="warning">{t('qBittorrent 未连接，暂时无法导入 PT 链接。')}</InlineNotice>
      ) : null}

      <form className="torrent-import-form" onSubmit={onPreview}>
        <label className="sr-only" htmlFor="pt-import-input">{t('PT 下载链接')}</label>
        <textarea
          id="pt-import-input"
          value={input}
          rows={5}
          maxLength={120_000}
          placeholder={'https://rss.m-team.io/api/rss/fetch?...&onlyFav=1&dl=1&sign=...\nhttps://www.example-pt.net/download.php?id=123&passkey=...'}
          onChange={(event) => updateInput(event.target.value)}
          disabled={busy}
        />
        <div className="watch-inline-actions">
          <Button type="submit" variant="secondary" disabled={!input.trim() || busy}>
            <ScanSearch className={previewImport.isPending ? 'spin' : ''} aria-hidden="true" />
            {previewImport.isPending ? t('正在解析') : t('解析预览')}
          </Button>
          <StatusBadge tone="info">jav-pilot-pt</StatusBadge>
        </div>
      </form>

      {preview ? (
        <div className="torrent-import-preview">
          <div className="torrent-import-summary" role="status">
            <div>
              <strong>
                {readyItems.length
                  ? t('解析到 {count} 条可下载 PT 种子', { count: readyItems.length })
                  : t('未解析到可下载的 PT 种子')}
              </strong>
              <span>
                {failedItems.length
                  ? t('{count} 条展开或解析失败，可继续确认其余有效项。', { count: failedItems.length })
                  : t('勾选需要的条目后确认下载，不会自动加入 qB。')}
              </span>
            </div>
            {readyItems.length ? (
              <label className="toggle">
                <input
                  type="checkbox"
                  checked={selectedCount === readyItems.length && readyItems.length > 0}
                  onChange={(event) => selectAllReady(event.target.checked)}
                  disabled={busy}
                />
                <span>{t('全选可下载项')}</span>
              </label>
            ) : null}
          </div>

          <ul className="torrent-import-items" aria-label={t('PT 导入预览')}>
            {preview.items.map((item) => {
              const ready = item.status === 'ready'
              const checked = ready && selected.has(item.url)
              return (
                <li className={`torrent-import-item import-${item.status}`} key={`${item.url}:${item.info_hash || item.error || ''}`}>
                  <div className="torrent-import-item-main">
                    {ready ? (
                      <label className="torrent-import-item-select">
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={busy}
                          onChange={() => toggleUrl(item.url)}
                        />
                        <strong title={item.display_name || item.url}>{item.display_name || item.url}</strong>
                      </label>
                    ) : (
                      <strong title={item.url}>{item.url}</strong>
                    )}
                    <code title={item.url}>{item.url}</code>
                    {item.error ? <span className="torrent-import-item-error">{item.error}</span> : null}
                    {ready && typeof item.exact_length === 'number' && item.exact_length > 0 ? (
                      <span className="torrent-import-item-content-meta">{formatBytes(item.exact_length)}</span>
                    ) : null}
                  </div>
                  <div className="torrent-import-item-meta">
                    <StatusBadge tone={ready ? 'success' : 'danger'}>
                      {ready ? t('可下载') : t('解析失败')}
                    </StatusBadge>
                    {item.info_hash ? <code title={item.info_hash}>{item.info_hash.slice(0, 12)}</code> : null}
                  </div>
                </li>
              )
            })}
          </ul>

          {!downloaderOnline ? (
            <InlineNotice tone="warning" role="status">
              {downloaderChecking
                ? t('正在检查 qBittorrent；预览会保留，连接确认后即可提交。')
                : t('qBittorrent 当前不可用；预览会保留，恢复连接后才能提交。')}
            </InlineNotice>
          ) : null}

          <LibrarySelect value={libraryId} onChange={setLibraryId} />

          <div className="torrent-import-actions">
            <Button
              type="button"
              className="torrent-import-submit-button"
              variant="primary"
              disabled={!canSubmit}
              onClick={submitSelected}
            >
              <Download aria-hidden="true" />
              {submitImport.isPending
                ? t('正在加入')
                : t('确认下载 {count} 个任务', { count: selectedCount })}
            </Button>
            <Button
              type="button"
              className="torrent-import-clear-button"
              size="small"
              variant="ghost"
              disabled={busy}
              onClick={() => {
                setPreview(null)
                setSelected(new Set())
              }}
            >
              <X aria-hidden="true" />
              {t('清除预览')}
            </Button>
          </div>
        </div>
      ) : null}

      {lastResult?.items.length ? (
        <div className="torrent-import-result">
          <ul className="torrent-import-items" aria-label={t('PT 导入结果')}>
            {lastResult.items.map((item) => (
              <li className={`torrent-import-item import-${item.status}`} key={`${item.url}:${item.info_hash || item.error || ''}`}>
                <div className="torrent-import-item-main">
                  <strong title={item.display_name || item.url}>{item.display_name || item.url}</strong>
                  <code title={item.url}>{item.url}</code>
                  {item.error ? <span className="torrent-import-item-error">{item.error}</span> : null}
                </div>
                <div className="torrent-import-item-meta">
                  <StatusBadge tone={item.status === 'added' ? 'success' : 'danger'}>
                    {item.status === 'added' ? t('已添加') : t('添加失败')}
                  </StatusBadge>
                  {item.info_hash ? <code title={item.info_hash}>{item.info_hash.slice(0, 12)}</code> : null}
                </div>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  )
}
