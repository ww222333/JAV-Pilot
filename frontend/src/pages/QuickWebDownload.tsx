import '../styles/downloadLayout.css'
import { useQueryClient } from '@tanstack/react-query'
import { Check, Download, LoaderCircle } from 'lucide-react'
import { useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { DownloadConfirmDialog } from '../components/DownloadConfirmDialog'
import { useDownloadTarget } from '../components/DownloadTargetSelect'
import { useToast } from '../components/ToastProvider'
import { Button } from '../components/ui'
import { api } from '../lib/api'
import { downloadHistorySummary } from '../lib/downloadHistory'
import { createWebDownloadIntentKey, WEB_DOWNLOAD_HISTORY_QUERY_ROOT } from '../lib/webDownloads'
import { t } from '../lib/i18n'

type QuickState =
  | { phase: 'idle' | 'checking' | 'adding' | 'added' | 'target' }
  | { phase: 'confirm'; summary: string }

/**
 * One-tap Web download for one work, directly from a search result. The download
 * history is checked first so a work that already exists is not queued again
 * without an explicit confirmation.
 */
export function QuickWebDownload({ code, disabled = false }: { code: string; disabled?: boolean }) {
  const toast = useToast()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { libraryId, setLibraryId, contentType, setContentType, primaryId, targetReady } = useDownloadTarget()
  const [state, setState] = useState<QuickState>({ phase: 'idle' })
  const idempotencyKey = useRef('')

  async function add() {
    setState({ phase: 'adding' })
    idempotencyKey.current ||= createWebDownloadIntentKey()
    try {
      const effectiveLibraryId = libraryId || (contentType ? '' : primaryId)
      await api.addWebDownload(code, idempotencyKey.current, {
        ...(effectiveLibraryId ? { libraryId: effectiveLibraryId } : {}),
        ...(contentType && !libraryId ? { contentType } : {}),
      })
      setState({ phase: 'added' })
      void queryClient.invalidateQueries({ queryKey: ['web-downloads'] })
      void queryClient.invalidateQueries({ queryKey: WEB_DOWNLOAD_HISTORY_QUERY_ROOT })
      toast.push(t('{code} Web 下载已加入队列', { code }), 'success')
    } catch (error) {
      setState({ phase: 'idle' })
      toast.push((error as Error).message, 'error')
    }
  }

  async function startAfterTarget() {
    if (!targetReady) return
    setState({ phase: 'checking' })
    try {
      const lookup = await api.downloadHistoryLookup([code])
      const summary = downloadHistorySummary(lookup.items[0])
      if (summary) {
        setState({ phase: 'confirm', summary })
        return
      }
    } catch {
      // The history check is advisory; the Web queue still deduplicates jobs.
    }
    await add()
  }

  if (state.phase === 'added') {
    return (
      <Button type="button" size="small" variant="secondary" onClick={() => navigate('/downloads?view=web')}>
        <Check aria-hidden="true" />
        {t('查看 Web 任务')}
      </Button>
    )
  }
  if (state.phase === 'confirm') {
    return (
      <div className="quick-web-confirm" role="group" aria-label={t('{code} 下载确认', { code })}>
        <span>{t('{summary}，仍要下载？', { summary: state.summary })}</span>
        <Button type="button" size="small" variant="primary" onClick={() => void add()}>{t('仍要下载')}</Button>
        <Button type="button" size="small" variant="ghost" onClick={() => setState({ phase: 'idle' })}>{t('取消')}</Button>
      </div>
    )
  }
  const busy = state.phase === 'checking' || state.phase === 'adding'
  return (
    <>
      <Button
        type="button"
        size="small"
        variant="secondary"
        disabled={disabled || busy}
        onClick={() => setState({ phase: 'target' })}
        aria-busy={busy}
      >
        {busy ? <LoaderCircle className="spin" aria-hidden="true" /> : <Download aria-hidden="true" />}
        {state.phase === 'checking' ? t('检查记录') : state.phase === 'adding' ? t('正在添加') : t('一键 Web 下载')}
      </Button>
      <DownloadConfirmDialog
        open={state.phase === 'target'}
        title={t('下载确认')}
        summary={code}
        libraryId={libraryId}
        contentType={contentType}
        pathMode="web"
        confirming={busy}
        confirmReady={targetReady}
        confirmLabel={t('开始 Web 下载')}
        onLibraryIdChange={setLibraryId}
        onContentTypeChange={setContentType}
        onConfirm={() => void startAfterTarget()}
        onClose={() => {
          if (!busy) setState({ phase: 'idle' })
        }}
      />
    </>
  )
}
