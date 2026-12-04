import { useEffect, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Database, Puzzle } from 'lucide-react'
import { requestJson } from '../lib/api'
import { browserImportScript } from '../lib/browserImport'
import { saveBlob } from '../lib/saveBlob'
import { t } from '../lib/i18n'
import { useToast } from '../components/ToastProvider'
import { Button, Field, InlineNotice, SkeletonRows } from '../components/ui'

const AMANE_FIELDS = `{
  "code": "code",
  "title": "title",
  "release_date": "release",
  "duration_minutes": "runtime",
  "rating": "scores.dmm",
  "makers": "studio",
  "publishers": "publisher",
  "series": "series",
  "actors": "actors",
  "directors": "directors",
  "tags": "tags",
  "description": "plot"
}`

const AMANE_URL = 'http://192.168.1.4:8787/amane/{code}.json'

export function SourceSettings() {
  const q = useQuery({
    queryKey: ['custom-source'],
    queryFn: () =>
      requestJson<{ url: string; fields: Record<string, string> }>('/api/metadata/custom-source'),
  })
  const toast = useToast()
  const [url, setUrl] = useState('')
  const [fieldsText, setFieldsText] = useState(AMANE_FIELDS)
  useEffect(() => {
    if (!q.data) return
    setUrl(q.data.url)
    setFieldsText(JSON.stringify(q.data.fields, null, 2))
  }, [q.data])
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
  function applyAmanePreset() {
    setUrl(AMANE_URL)
    setFieldsText(AMANE_FIELDS)
    toast.push(t('已填入 Amane 推荐配置，请确认 IP 后保存'), 'success')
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
            save.mutate({ url, fields: fieldsText })
          }}
        >
          <Field className="field-span-2" label={t('资料接口地址（须含英文 {code}；局域网用 http://内网IP:端口，公网须 HTTPS）')}>
            <input
              name="url"
              type="text"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              placeholder={AMANE_URL}
            />
          </Field>
          <Field className="field-span-2" label={t('字段映射（只填映射对象，不要粘贴整份资料 JSON；勿写 cover）')}>
            <textarea
              name="fields"
              spellCheck={false}
              rows={12}
              value={fieldsText}
              onChange={(event) => setFieldsText(event.target.value)}
              placeholder={AMANE_FIELDS}
            />
          </Field>
          <div className="form-footer field-span-full">
            <Button type="button" onClick={applyAmanePreset}>{t('填入 Amane 推荐配置')}</Button>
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
