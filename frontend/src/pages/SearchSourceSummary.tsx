import type { SiteSettings, WorkResult } from '../types'
import { sourceName } from './WorkUi'
import { t } from '../lib/i18n'
import { serviceErrorMessage } from '../lib/presentation'

interface SourceSummaryItem {
  id: string
  name: string
  count: number
  note: string
  state: 'ok' | 'skipped' | 'unavailable' | 'pending'
}

function sourceFailure(message: string): string {
  if (/timeout|timed out|超时/i.test(message)) return t('请求超时，请重试')
  if (/capacity is busy|browser fetch capacity|繁忙/i.test(message)) return t('浏览器请求繁忙，请稍后重试')
  if (/challenge|verification|验证/i.test(message)) return t('站点访问验证未完成，请重试')
  if (/permission denied/i.test(message)) return t('浏览器目录权限不足，请检查服务运行用户和目录权限')
  if (/browser executable missing/i.test(message)) return t('镜像缺少浏览器程序')
  if (/display server unavailable/i.test(message)) return t('浏览器显示服务不可用')
  if (/browser profile locked/i.test(message)) return t('浏览器会话目录被占用')
  if (/playwright|browser runtime|browser startup|cannot launch/i.test(message)) return t('站点浏览器启动失败，请检查服务日志')
  if (/搜索频率|rate.?limit|HTTP 429/i.test(message)) return t('站点限制搜索频率，请稍后重试')
  if (/HTTP 403|firewall/i.test(message)) return t('站点拒绝访问，请检查网络或代理')
  return serviceErrorMessage(message, t('访问失败，请检查站点测试结果或服务日志'))
}

export function summarizeSources(
  sourceIds: readonly string[],
  sites: readonly SiteSettings[],
  results: readonly WorkResult[],
  skipped: Readonly<Record<string, string>>,
  errors: Readonly<Record<string, string>>,
  busy: boolean,
): SourceSummaryItem[] {
  return sourceIds.map((id) => {
    const count = results.filter((result) => result.sources.some((source) => source.source_id === id)).length
    const name = sourceName(id, sites)
    if (skipped[id]) return { id, name, count, note: skipped[id], state: 'skipped' }
    if (errors[id]) return {
      id, name, count,
      note: (count ? t('已返回部分结果') + ' · ' : '') + sourceFailure(errors[id]),
      state: 'unavailable',
    }
    if (busy && !count) return { id, name, count, note: t('搜索中'), state: 'pending' }
    return { id, name, count, note: !busy && !count ? t('未找到匹配结果') : '', state: 'ok' }
  })
}

/**
 * One neutral line explaining where every selected source's results went,
 * including sources that could not take part in this query.
 */
export function SearchSourceSummary({ items }: { items: SourceSummaryItem[] }) {
  if (!items.length) return null
  return (
    <ul className="search-source-summary" aria-label={t('各来源结果')}>
      {items.map((item) => (
        <li key={item.id} className={`source-summary-${item.state}`}>
          <span>{item.name}</span>
          {item.state === 'ok' || item.count ? <strong>{item.count}</strong> : null}
          {item.note ? <small>{item.note}</small> : null}
        </li>
      ))}
    </ul>
  )
}
