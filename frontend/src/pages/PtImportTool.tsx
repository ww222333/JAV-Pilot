import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { type FormEvent, useState } from 'react'

import { useToast } from '../components/ToastProvider'
import { Button, InlineNotice, StatusBadge } from '../components/ui'
import { api } from '../lib/api'
import { t } from '../lib/i18n'

export function PtImportTool({
  downloaderOnline,
  downloaderChecking,
}: {
  downloaderOnline: boolean
  downloaderChecking: boolean
}) {
  const toast = useToast()
  const queryClient = useQueryClient()
  const [input, setInput] = useState('')
  const [lastResult, setLastResult] = useState<Awaited<ReturnType<typeof api.submitPtImport>> | null>(null)

  const submit = useMutation({
    mutationFn: () => api.submitPtImport(input),
    onSuccess: (payload) => {
      setLastResult(payload)
      void queryClient.invalidateQueries({ queryKey: ['downloads'] })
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

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (!input.trim() || submit.isPending) return
    submit.mutate()
  }

  return (
    <form className="torrent-import-tool" onSubmit={onSubmit}>
      <p className="watch-help">
        {t('支持 HTTPS 种子直链，或收藏 RSS（如馒头 onlyFav）。导入后会立刻加入 qB，不是先预览再选；任务打上 jav-pilot-pt 标签。')}
      </p>
      {!downloaderOnline && !downloaderChecking ? (
        <InlineNotice tone="warning">{t('qBittorrent 未连接，暂时无法导入 PT 链接。')}</InlineNotice>
      ) : null}
      <label className="sr-only" htmlFor="pt-import-input">{t('PT 下载链接')}</label>
      <textarea
        id="pt-import-input"
        value={input}
        rows={5}
        maxLength={120_000}
        placeholder={'https://rss.m-team.io/api/rss/fetch?...&onlyFav=1&dl=1&sign=...\nhttps://www.example-pt.net/download.php?id=123&passkey=...'}
        onChange={(event) => setInput(event.target.value)}
        disabled={submit.isPending}
      />
      <div className="watch-inline-actions">
        <Button type="submit" variant="primary" disabled={!input.trim() || !downloaderOnline || submit.isPending}>
          <Download aria-hidden="true" />
          {submit.isPending ? t('正在导入') : t('解析并下载到 PT 队列')}
        </Button>
        <StatusBadge tone="info">jav-pilot-pt</StatusBadge>
      </div>
      {lastResult?.items.length ? (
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
      ) : null}
    </form>
  )
}
