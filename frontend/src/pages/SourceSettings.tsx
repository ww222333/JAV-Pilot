import { useMutation, useQuery } from '@tanstack/react-query'
import { Database, Puzzle } from 'lucide-react'
import { requestJson } from '../lib/api'
import { browserImportScript } from '../lib/browserImport'
import { saveBlob } from '../lib/saveBlob'
import { t } from '../lib/i18n'
import { useToast } from '../components/ToastProvider'
import { Button, Field, InlineNotice, SkeletonRows } from '../components/ui'

export function SourceSettings() {
  const q = useQuery({
    queryKey: ['custom-source'],
    queryFn: () =>
      requestJson<{ url: string; fields: Record<string, string> }>('/api/metadata/custom-source'),
  })
  const toast = useToast()
  const save = useMutation({
    mutationFn: (value: { url: string; fields: string }) => {
      let fields: Record<string, string>
      try {
        const parsed: unknown = JSON.parse(value.fields)
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          throw new Error(t('字段映射须为 JSON 对象'))
        }
        fields = parsed as Record<string, string>
      } catch (error) {
        if (error instanceof SyntaxError) {
          throw new Error(t('字段映射 JSON 无效'))
        }
        throw error
      }
      return requestJson('/api/metadata/custom-source', {
        method: 'POST',
        body: JSON.stringify({ url: value.url.trim(), fields }),
      })
    },
    onSuccess: () => {
      void q.refetch()
      toast.push(t('已保存'), 'success')
    },
    onError: (e: Error) => toast.push(e.message, 'error'),
  })
  function install() {
    const contents = browserImportScript(location.origin)
    saveBlob(new Blob([contents], { type: 'text/javascript' }), 'jav-pilot.user.js')
  }
  return (
    <>
      <div className="settings-section-header">
        <div><Database aria-hidden="true" /><h2>{t('自定义资料源')}</h2></div>
      </div>
      {q.isPending ? <SkeletonRows /> : q.isError ? (
        <InlineNotice tone="danger">{q.error.message}</InlineNotice>
      ) : (
        <form
          className="settings-form-grid"
          onSubmit={(event) => {
            event.preventDefault()
            const form = new FormData(event.currentTarget)
            save.mutate({ url: String(form.get('url')), fields: String(form.get('fields')) })
          }}
        >
          <Field className="field-span-2" label={t('资料接口地址，番号用 {code}；公网须 HTTPS，局域网可用 http://内网IP:端口')}>
            <input
              name="url"
              type="text"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              defaultValue={q.data.url}
              placeholder="http://192.168.1.4:8787/amane/{code}.json"
            />
          </Field>
          <Field className="field-span-2" label={t('字段映射（只填映射对象，不要粘贴整份资料 JSON；勿写 cover）')}>
            <textarea
              name="fields"
              spellCheck={false}
              rows={12}
              defaultValue={JSON.stringify(q.data.fields, null, 2)}
              placeholder={'{\n  "code": "code",\n  "title": "title",\n  "release_date": "release",\n  "duration_minutes": "runtime",\n  "rating": "scores.dmm",\n  "makers": "studio",\n  "publishers": "publisher",\n  "series": "series",\n  "actors": "actors",\n  "directors": "directors",\n  "tags": "tags",\n  "description": "plot"\n}'}
            />
          </Field>
          <div className="form-footer field-span-full">
            <Button variant="primary" type="submit" disabled={save.isPending}>{t('保存')}</Button>
          </div>
        </form>
      )}
      <div className="settings-section-header source-browser-install">
        <div><Puzzle aria-hidden="true" /><h2>{t('浏览器入库')}</h2></div>
        <Button size="small" onClick={install}>{t('下载用户脚本')}</Button>
      </div>
    </>
  )
}
