import '../styles/organizerLayout.css'
import { AdaptiveDisclosure } from '../components/AdaptiveDisclosure'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, Braces, ChevronDown, ChevronRight, Globe2, Plus, RefreshCw, Save, SlidersHorizontal, TestTube2, Trash2, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'

import { SettingsSaveError } from '../components/SettingsSaveError'
import { useSettingsDraft } from '../lib/settingsDraft'
import { useToast } from '../components/ToastProvider'
import { Button, EmptyState, Field, IconButton, InlineNotice, PageHeader, SkeletonRows, StatusBadge, Toggle } from '../components/ui'
import { api } from '../lib/api'
import '../styles/organizer.css'
import { splitTerms } from '../lib/format'
import { moveOrganizerRule, summarizeRule } from '../lib/organizer'
import { useQbLibraries } from '../lib/qbLibraries'
import { LibraryPathPickerButton } from '../components/LibraryPathPicker'
import type { AppSettings, OrganizerRule, OrganizerTransferMode, QbLibraryProfile } from '../types'
import { t } from '../lib/i18n'

const TRANSFER_MODE_OPTIONS: ReadonlyArray<{ value: OrganizerTransferMode; label: string }> = [
  { value: 'hardlink', label: '硬链接（保留源文件做种）' },
  { value: 'move', label: '移动' },
  { value: 'copy', label: '复制' },
]

function transferMode(value: string | undefined, fallback: OrganizerTransferMode): OrganizerTransferMode {
  return value === 'hardlink' || value === 'move' || value === 'copy' ? value : fallback
}

function isAbsoluteContainerPath(value: string): boolean {
  const text = value.trim()
  return Boolean(text)
    && text.startsWith('/')
    && !text.startsWith('//')
    && text !== '/'
    && !text.includes('\\')
    && !text.split('/').includes('..')
}

function pathOptions(
  libraries: readonly QbLibraryProfile[],
  kind: 'download' | 'target',
  current: string,
): Array<{ value: string; label: string }> {
  const seen = new Set<string>()
  const options: Array<{ value: string; label: string }> = []
  const push = (path: string, label: string) => {
    const value = path.trim()
    if (!value || seen.has(value)) return
    seen.add(value)
    options.push({ value, label })
  }
  for (const library of libraries) {
    const name = library.name.trim() || library.id
    if (kind === 'download') {
      push(library.save_path, t('{name} · 下载 {path}', { name, path: library.save_path }))
    } else {
      push(
        library.app_library_path,
        t('{name} · 媒体库 {path}', { name, path: library.app_library_path }),
      )
      if (library.web_download_path?.trim()) {
        push(
          library.web_download_path,
          t('{name} · Web {path}', { name, path: library.web_download_path }),
        )
      }
      if (library.library_path?.trim() && library.library_path !== library.app_library_path) {
        push(
          library.library_path,
          t('{name} · qB {path}', { name, path: library.library_path }),
        )
      }
    }
  }
  const leftover = current.trim()
  if (leftover && !seen.has(leftover)) {
    options.unshift({ value: leftover, label: t('当前 {path}', { path: leftover }) })
  }
  return options
}

function validateOrganizerDraft(settings: AppSettings): string | null {
  const rules = settings.organizer?.rules ?? []
  for (const [index, rule] of rules.entries()) {
    const label = rule.name.trim() || t('第 {n} 条规则', { n: index + 1 })
    if (!rule.name.trim()) {
      return t('{label}：规则名称为必填', { label })
    }
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(rule.id.trim())) {
      return t('{label}：规则 ID 必填，且只能用小写字母、数字、下划线或连字符', { label })
    }
    for (const [field, path] of [
      [t('下载目录'), rule.actions.save_path || ''],
      [t('目标目录'), rule.actions.target_path || ''],
    ] as const) {
      const text = path.trim()
      if (!text) continue
      if (!isAbsoluteContainerPath(text)) {
        return t('{label}：{field}须选择容器内目录', { label, field })
      }
    }
  }
  const ids = rules.map((rule) => rule.id.trim().toLowerCase()).filter(Boolean)
  if (new Set(ids).size !== ids.length) {
    return t('规则 ID 不能重复')
  }
  return null
}

function newRule(index: number): OrganizerRule {
  return {
    id: `rule-${Date.now().toString(36)}-${index}`,
    name: t('新整理规则'),
    enabled: true,
    priority: Math.min(99_999, (index + 1) * 100),
    match: {
      sources: [],
      title_contains: [],
      magnet_name_contains: [],
      code_regex: '',
    },
    actions: {
      content_type: '',
      category: '',
      save_path: '',
      target_path: '',
      transfer: 'hardlink',
      tags: 'jav-pilot',
    },
  }
}

export function OrganizerPage() {
  const toast = useToast()
  const queryClient = useQueryClient()
  const { libraries, mountRoot } = useQbLibraries()
  const { settings, draft, setDraft, loadedRevision, editRevision, acceptSaved, reloadSaved } = useSettingsDraft()
  const [advancedText, setAdvancedText] = useState('')
  const [advancedDirty, setAdvancedDirty] = useState(false)
  const [advancedError, setAdvancedError] = useState('')
  const [advancedApplying, setAdvancedApplying] = useState(false)
  const previewRevision = useRef(0)
  const [sample, setSample] = useState({
    source: 'javbus',
    code: '',
    title: '',
    name: '',
  })
  const [previewResult, setPreviewResult] = useState<{
    matched: boolean
    name?: string
    destination?: {
      category: string
      save_path: string
    }
  } | null>(null)

  useEffect(() => {
    const sites = settings.data?.settings.sites ?? []
    if (sites.some((site) => site.id === sample.source && site.enabled)) return
    const source = sites.find((site) => site.enabled && site.capabilities.includes('metadata_search'))?.id
    if (source) setSample((current) => ({ ...current, source }))
  }, [sample.source, settings.data?.settings.sites])
  useEffect(() => {
    if (draft && !advancedDirty) setAdvancedText(JSON.stringify(draft.organizer.rules, null, 2))
  }, [advancedDirty, draft])
  useEffect(() => {
    previewRevision.current += 1
    setPreviewResult(null)
  }, [draft, sample])

  const save = useMutation({
    mutationFn: ({ value, expectedRevision }: { value: AppSettings; expectedRevision: string; revision: number }) => api.saveSettings(value, expectedRevision),
    onSuccess: (snapshot, submission) => {
      const current = acceptSaved(snapshot, submission.revision)
      if (current) setAdvancedDirty(false)
      void queryClient.invalidateQueries({ queryKey: ['runtime'] })
      toast.push(current ? t('整理规则已保存') : t('整理规则已保存，当前仍有未保存修改'), 'success')
    },
    onError: (error) => toast.push((error as Error).message, 'error'),
  })
  const preview = useMutation({
    mutationFn: ({ settings, sample: previewSample }: {
      revision: number
      settings: AppSettings
      sample: typeof sample
    }) =>
      api.organizerPreview({
        settings,
        sample: {
          name: previewSample.name,
          result: {
            source: previewSample.source,
            code: previewSample.code,
            title: previewSample.title,
          },
          magnet_info: { display_name: previewSample.name },
        },
      }),
    onMutate: () => setPreviewResult(null),
    onSuccess: (value, variables) => {
      if (variables.revision !== previewRevision.current) return
      setPreviewResult({
        matched: value.matched,
        name: value.rule?.name,
        destination: value.destination ?? undefined,
      })
    },
    onError: (error, variables) => {
      if (variables.revision === previewRevision.current) toast.push((error as Error).message, 'error')
    },
  })

  const enabledCount = useMemo(() => draft?.organizer.rules.filter((rule) => rule.enabled).length ?? 0, [draft])

  if (settings.isError && !draft)
    return (
      <div className="page">
        <EmptyState
          role="alert"
          title={t('无法加载整理规则')}
          description={t('读取整理配置时发生错误：{message}', { message: (settings.error as Error).message })}
          action={
            <Button onClick={() => void settings.refetch()} disabled={settings.isFetching}>
              <RefreshCw className={settings.isFetching ? 'spin' : ''} aria-hidden="true" />
              {settings.isFetching ? t('重试中') : t('重新加载')}
            </Button>
          }
        />
      </div>
    )
  if (settings.isLoading || !draft)
    return (
      <div className="page">
        <SkeletonRows count={5} />
      </div>
    )

  const rules = draft.organizer.rules
  const savedRuleIds = new Set((settings.data?.settings.organizer.rules ?? []).map((rule) => rule.id))
  const updateRule = (index: number, next: OrganizerRule) => {
    setDraft((current) => {
      if (!current) return current
      const copy = structuredClone(current)
      copy.organizer.rules[index] = next
      return copy
    })
  }
  const moveRule = (index: number, direction: -1 | 1) => {
    const target = index + direction
    if (target < 0 || target >= rules.length) return
    setDraft((current) => {
      if (!current) return current
      const copy = structuredClone(current)
      copy.organizer.rules = moveOrganizerRule(copy.organizer.rules, index, direction)
      return copy
    })
  }
  const removeRule = (index: number) => {
    setDraft((current) => {
      if (!current) return current
      const copy = structuredClone(current)
      copy.organizer.rules.splice(index, 1)
      return copy
    })
  }

  async function applyAdvancedJson() {
    try {
      if (!draft) throw new Error(t('设置尚未加载完成'))
      const parsed = JSON.parse(advancedText)
      if (!Array.isArray(parsed)) throw new Error(t('高级 JSON 必须是规则数组'))
      const validationRevision = editRevision.current
      setAdvancedApplying(true)
      const normalized = await api.validateSettings({
        ...draft,
        organizer: { ...draft.organizer, rules: parsed },
      })
      if (editRevision.current !== validationRevision) {
        setAdvancedError(t('校验期间又有新的修改，请重新应用高级 JSON'))
        return
      }
      setDraft(normalized)
      setAdvancedDirty(false)
      setAdvancedError('')
      toast.push(t('高级 JSON 已应用到草稿'), 'success')
    } catch (error) {
      setAdvancedError((error as Error).message)
    } finally {
      setAdvancedApplying(false)
    }
  }

  return (
    <div className="page organizer-page">
      <PageHeader
        title={t('分类整理')}
        description={t('下载完成后自动归档到媒体库')}
        actions={
          <>
            <StatusBadge tone={draft.organizer.enabled ? 'success' : 'warning'}>{t('{enabledCount} 条规则启用', { enabledCount })}</StatusBadge>
            <Button
              variant="primary"
              onClick={() => {
                const error = validateOrganizerDraft(draft)
                if (error) {
                  toast.push(error, 'error')
                  return
                }
                save.mutate({
                  value: structuredClone(draft),
                  expectedRevision: loadedRevision,
                  revision: editRevision.current,
                })
              }}
              disabled={save.isPending}
            >
              <Save aria-hidden="true" />
              {save.isPending ? t('保存中') : t('保存规则')}
            </Button>
          </>
        }
      />

      <SettingsSaveError error={save.error} onReload={async () => {
        await reloadSaved()
        setAdvancedDirty(false)
        setAdvancedError('')
        save.reset()
      }} />
      <AdaptiveDisclosure title={t('整理做什么')}>
      <InlineNotice tone="info">
        <strong>{t('整理做什么')}</strong>
        <span>
          {t('通过搜索页加入 qBittorrent 的作品会按命中规则写入下载目录，完成后按该规则的目标目录与入库方式落盘并补全元数据。默认规则只需选目录与入库方式；标题/磁链等匹配条件在高级设置里。目录从设置页媒体库中选择（目标目录还可浏览挂载根）；留空则用设置页根目录。')}
        </span>
      </InlineNotice>
      </AdaptiveDisclosure>
      <section className="editor-workspace" aria-label={t('整理规则编辑器')}>
        <div className="organizer-toolbar">
          <Toggle
            label={t('启用自动整理')}
            checked={draft.organizer.enabled}
            onChange={(event) =>
              setDraft({
                ...draft,
                organizer: {
                  ...draft.organizer,
                  enabled: event.target.checked,
                },
              })
            }
          />
          <Button
            type="button"
            onClick={() =>
              setDraft({
                ...draft,
                organizer: {
                  ...draft.organizer,
                  rules: [...rules, newRule(rules.length)],
                },
              })
            }
            disabled={rules.length >= 80}
          >
            <Plus aria-hidden="true" />
            {t('添加规则')}
          </Button>
        </div>

        {draft._config_error ? <InlineNotice tone="danger">{draft._config_error}</InlineNotice> : null}

        <section className="rule-list" aria-label={t('整理规则')}>
          {!rules.length ? (
            <EmptyState
              title={t('暂无整理规则')}
              action={
                <Button
                  onClick={() =>
                    setDraft({
                      ...draft,
                      organizer: { ...draft.organizer, rules: [newRule(0)] },
                    })
                  }
                >
                  <Plus aria-hidden="true" />
                  {t('添加规则')}
                </Button>
              }
            />
          ) : null}
          {rules.map((rule, index) => (
            <RuleEditor
              rule={rule}
              index={index}
              count={rules.length}
              siteOptions={draft.sites}
              libraries={libraries}
              mountRoot={mountRoot}
              initiallyExpanded={!savedRuleIds.has(rule.id)}
              onChange={(next) => updateRule(index, next)}
              onMove={(direction) => moveRule(index, direction)}
              onRemove={() => removeRule(index)}
              key={rule.id}
            />
          ))}
        </section>
      </section>

      <details className="preview-section organizer-preview">
        <summary className="section-toolbar">
          <div>
            <h2>{t('测试规则')}</h2>
            <span>{t('输入一个作品的信息，看看会保存到哪里（使用未保存的草稿）')}</span>
          </div>
          {previewResult ? <StatusBadge tone={previewResult.matched ? 'success' : 'warning'}>{previewResult.matched ? t('命中 {value}', { value: previewResult.name || '' }) : t('未命中')}</StatusBadge> : null}
          <ChevronDown aria-hidden="true" />
        </summary>
        <div className="preview-form">
          <Field label={t('站点')}>
            <select value={sample.source} onChange={(event) => setSample({ ...sample, source: event.target.value })}>
              {draft.sites.map((site) => (
                <option value={site.id} key={site.id}>
                  {site.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label={t('番号')}>
            <input value={sample.code} onChange={(event) => setSample({ ...sample, code: event.target.value })} />
          </Field>
          <Field label={t('标题')}>
            <input value={sample.title} onChange={(event) => setSample({ ...sample, title: event.target.value })} />
          </Field>
          <Field label={t('磁链名称')}>
            <input value={sample.name} onChange={(event) => setSample({ ...sample, name: event.target.value })} />
          </Field>
          <Button
            variant="secondary"
            onClick={() => preview.mutate({
              revision: previewRevision.current,
              settings: structuredClone(draft),
              sample: { ...sample },
            })}
            disabled={preview.isPending}
          >
            <TestTube2 aria-hidden="true" />
            {preview.isPending ? t('测试中') : t('测试匹配')}
          </Button>
        </div>
        {previewResult?.matched && previewResult.destination ? (
          <InlineNotice tone="success" role="status">
            {t('最终下载目标：分类 {category} · {save_path}', { category: previewResult.destination.category, save_path: previewResult.destination.save_path })}
          </InlineNotice>
        ) : null}
      </details>

      <details className="advanced-editor">
        <summary>
          <Braces aria-hidden="true" />
          {t('高级：直接编辑规则 JSON')}
          <ChevronDown className="disclosure-chevron" aria-hidden="true" />
        </summary>
        <Field label={t('整理规则 JSON')} error={advancedError}>
          <textarea
            value={advancedText}
            onChange={(event) => {
              editRevision.current += 1
              setAdvancedText(event.target.value)
              setAdvancedDirty(true)
              setAdvancedError('')
            }}
            rows={18}
            spellCheck={false}
          />
        </Field>
        <Button onClick={() => void applyAdvancedJson()} disabled={advancedApplying}>
          {advancedApplying ? t('校验中') : t('应用到草稿')}
        </Button>
      </details>
    </div>
  )
}

function RuleEditor({
  rule,
  index,
  count,
  siteOptions,
  libraries,
  mountRoot,
  initiallyExpanded,
  onChange,
  onMove,
  onRemove,
}: {
  rule: OrganizerRule
  index: number
  count: number
  siteOptions: AppSettings['sites']
  libraries: readonly QbLibraryProfile[]
  mountRoot: string
  initiallyExpanded: boolean
  onChange: (rule: OrganizerRule) => void
  onMove: (direction: -1 | 1) => void
  onRemove: () => void
}) {
  const sources = rule.match.sources ?? []
  const titleTerms = rule.match.title_contains ?? []
  const magnetTerms = rule.match.magnet_name_contains ?? []
  const set = <K extends keyof OrganizerRule>(key: K, value: OrganizerRule[K]) => onChange({ ...rule, [key]: value })
  const setMatch = <K extends keyof OrganizerRule['match']>(key: K, value: OrganizerRule['match'][K]) => onChange({ ...rule, match: { ...rule.match, [key]: value } })
  const setAction = <K extends keyof OrganizerRule['actions']>(key: K, value: OrganizerRule['actions'][K]) => onChange({ ...rule, actions: { ...rule.actions, [key]: value } })
  const accessibleRuleName = t('{value}（第 {value2} 条）', { value: rule.name.trim() || t('未命名规则'), value2: index + 1 })
  // Saved rules collapse to one summary line; new rules open for editing.
  const [expanded, setExpanded] = useState(initiallyExpanded)
  const downloadOptions = pathOptions(libraries, 'download', rule.actions.save_path)
  const targetOptions = pathOptions(libraries, 'target', rule.actions.target_path ?? '')

  return (
    <article className={`rule-item ${rule.enabled ? '' : 'disabled'}`}>
      <header className="rule-item-header">
        <Toggle label={t('启用')} aria-label={t('启用规则 {accessibleRuleName}', { accessibleRuleName })} checked={rule.enabled} onChange={(event) => set('enabled', event.target.checked)} />
        <div className="rule-title-input">
          <label className="rule-name-field">
            <span className="field-label">
              {t('规则名称')}
              <span className="field-required" aria-hidden="true">*</span>
            </span>
            <input
              aria-label={t('规则名称：{accessibleRuleName}', { accessibleRuleName })}
              value={rule.name}
              onChange={(event) => set('name', event.target.value)}
              maxLength={100}
              required
            />
          </label>
          <span>{summarizeRule(rule)}</span>
        </div>
        <div className="rule-order-actions">
          <IconButton label={t('上移规则 {accessibleRuleName}', { accessibleRuleName })} size="small" onClick={() => onMove(-1)} disabled={index === 0}>
            <ArrowUp aria-hidden="true" />
          </IconButton>
          <IconButton label={t('下移规则 {accessibleRuleName}', { accessibleRuleName })} size="small" onClick={() => onMove(1)} disabled={index === count - 1}>
            <ArrowDown aria-hidden="true" />
          </IconButton>
          <IconButton label={t('删除规则 {accessibleRuleName}', { accessibleRuleName })} size="small" className="danger-icon" onClick={onRemove}>
            <Trash2 aria-hidden="true" />
          </IconButton>
          <Button type="button" size="small" variant="ghost" aria-expanded={expanded} onClick={() => setExpanded((value) => !value)}>
            {expanded ? t('收起') : t('编辑')}
          </Button>
        </div>
      </header>

      {expanded ? <>
      <section className="rule-section rule-destination-section">
        <div className="rule-section-heading">
          <h3>{t('保存到哪里')}</h3>
          <span>{t('从设置页已配置的媒体库中选择容器内目录；留空则用设置页对应根目录。目标目录还可点「选择目录」浏览挂载根下的子文件夹。')}</span>
        </div>
        <div className="rule-action-grid">
          <Field label={t('下载目录')} hint={t('可选；对应各媒体库的下载目录')} className="field-span-full">
            <div className="library-path-field">
              <select
                value={rule.actions.save_path}
                onChange={(event) => setAction('save_path', event.target.value)}
              >
                <option value="">{t('留空（设置页下载根）')}</option>
                {downloadOptions.map((option) => (
                  <option value={option.value} key={`dl-${option.value}`}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          </Field>
          <Field label={t('目标目录')} hint={t('可选；媒体库 / Web 目录，或浏览挂载根')} className="field-span-full">
            <div className="library-path-field">
              <select
                value={rule.actions.target_path ?? ''}
                onChange={(event) => setAction('target_path', event.target.value)}
              >
                <option value="">{t('留空（设置页整理根）')}</option>
                {targetOptions.map((option) => (
                  <option value={option.value} key={`tg-${option.value}`}>
                    {option.label}
                  </option>
                ))}
              </select>
              <LibraryPathPickerButton
                mountRoot={mountRoot}
                value={rule.actions.target_path || mountRoot}
                onPick={(path) => setAction('target_path', path)}
              />
            </div>
          </Field>
          <Field label={t('入库方式')} required>
            <select
              value={transferMode(rule.actions.transfer, 'hardlink')}
              onChange={(event) => setAction('transfer', transferMode(event.target.value, 'hardlink'))}
            >
              {TRANSFER_MODE_OPTIONS.map((option) => (
                <option value={option.value} key={option.value}>
                  {t(option.label)}
                </option>
              ))}
            </select>
          </Field>
          <Field label={t('标签')} hint={t('写入 qBittorrent，便于筛选')}>
            <input value={rule.actions.tags} onChange={(event) => setAction('tags', event.target.value)} />
          </Field>
        </div>
      </section>

      <details className="rule-advanced-settings">
        <summary>
          <span className="rule-advanced-title">
            <SlidersHorizontal aria-hidden="true" />
            {t('高级设置')}
          </span>
          <span>{t('标题/磁链匹配、番号正则、限制站点来源、优先级、类型与分类（通常无需修改）')}</span>
          <ChevronRight className="rule-advanced-chevron" aria-hidden="true" />
        </summary>
        <div className="rule-form-grid rule-advanced-grid">
          <Field
            label={t('标题包含')}
            hint={t('留空表示不限制；多个关键词用逗号分隔，命中任意一个即可')}
            className="field-span-2"
          >
            <TermsInput value={titleTerms} onChange={(value) => setMatch('title_contains', value)} />
          </Field>
          <Field
            label={t('磁链名称包含')}
            hint={t('留空表示不限制；多个关键词用逗号分隔，命中任意一个即可')}
            className="field-span-2"
          >
            <TermsInput value={magnetTerms} onChange={(value) => setMatch('magnet_name_contains', value)} />
          </Field>
          <Field label={t('规则 ID')} required hint={t('小写字母开头，仅字母数字_-')}>
            <input value={rule.id} onChange={(event) => set('id', event.target.value.toLowerCase())} maxLength={64} required />
          </Field>
          <Field label={t('优先级')} hint={t('数值越小越先匹配')}>
            <input type="number" min={0} max={99_999} value={rule.priority} onChange={(event) => set('priority', Number(event.target.value))} />
          </Field>
          <Field label={t('番号正则')}>
            <input value={rule.match.code_regex} onChange={(event) => setMatch('code_regex', event.target.value)} placeholder={t('正则表达式，留空表示不限')} />
          </Field>
          <Field label={t('内容类型')} hint={t('仅作标记，不影响下载或整理目录')}>
            <select
              value={rule.actions.content_type ?? ''}
              onChange={(event) =>
                setAction(
                  'content_type',
                  event.target.value as OrganizerRule['actions']['content_type'],
                )
              }
            >
              <option value="">{t('不指定')}</option>
              <option value="jav">{t('JAV')}</option>
              <option value="domestic">{t('国产')}</option>
              <option value="tv">{t('电视剧')}</option>
            </select>
          </Field>
          <Field label={t('qB 分类')} hint={t('留空继承设置页分类；填写时必须完全一致')}>
            <input value={rule.actions.category} onChange={(event) => setAction('category', event.target.value)} placeholder={t('留空继承当前分类')} />
          </Field>
          <SourceScopeEditor sources={sources} siteOptions={siteOptions} onChange={(next) => setMatch('sources', next)} />
        </div>
      </details>
      </> : null}
    </article>
  )
}

export function SourceScopeEditor({
  sources,
  siteOptions,
  onChange,
}: {
  sources: string[]
  siteOptions: AppSettings['sites']
  onChange: (sources: string[]) => void
}) {
  const scopeLabel = sources.length ? t('已限制 {count} 个站点', { count: sources.length }) : t('不限制')

  return (
    <details className="source-scope-editor">
      <summary>
        <span className="source-scope-title">
          <Globe2 aria-hidden="true" />
          <span>{t('限制站点来源')}</span>
        </span>
        <StatusBadge tone={sources.length ? 'info' : 'neutral'}>{scopeLabel}</StatusBadge>
        <ChevronRight className="source-scope-chevron" aria-hidden="true" />
      </summary>
      <div className="source-scope-content">
        <div className="source-scope-options" role="group" aria-label={t('选择要限制的站点')}>
          {siteOptions.length ? (
            siteOptions.map((site) => (
              <label key={site.id}>
                <input
                  type="checkbox"
                  checked={sources.includes(site.id)}
                  onChange={(event) => onChange(event.target.checked ? [...sources, site.id] : sources.filter((item) => item !== site.id))}
                />
                <span>{site.name}</span>
              </label>
            ))
          ) : (
            <span className="source-scope-empty">{t('暂无可用站点')}</span>
          )}
        </div>
        {sources.length ? (
          <Button type="button" size="small" variant="ghost" onClick={() => onChange([])}>
            <X aria-hidden="true" />
            {t('取消限制')}
          </Button>
        ) : null}
      </div>
    </details>
  )
}

function TermsInput({ value, onChange }: { value: string[]; onChange: (value: string[]) => void }) {
  const [raw, setRaw] = useState(value.join(', '))
  const focused = useRef(false)
  const serialized = value.join(', ')

  useEffect(() => {
    if (!focused.current) setRaw(serialized)
  }, [serialized])

  return (
    <input
      value={raw}
      onFocus={() => {
        focused.current = true
      }}
      onChange={(event) => {
        setRaw(event.target.value)
        onChange(splitTerms(event.target.value))
      }}
      onBlur={() => {
        focused.current = false
        setRaw(splitTerms(raw).join(', '))
      }}
    />
  )
}
