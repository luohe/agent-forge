'use client'

/**
 * trigger-session-continuity P1: 配置 trigger 的会话策略。
 *
 * 三选一(mutually exclusive):
 *  - "none"      — 每次新对话(默认,等价旧行为)
 *  - "trigger"   — 同一对话(此触发器始终 resume 同一 session)
 *  - "extract"   — 按字段(webhook 源专用,jsonpath 抽取)
 *
 * plugin 触发器默认走 "none";实际启用与否由插件自身 TriggerConversation.key
 * 决定,UI 上仅做提示。extractor 在 schedule/plugin 模式下不渲染。
 *
 * 同时也编辑 ``continuity_window_seconds``(秒),空或 0 默认 1800。
 * 窗口期编辑器:webhook/schedule 仅在 mode ≠ none 时渲染;plugin 始终渲染 ——
 * 插件可在任何 mode 下返回 conversation.key,续跑窗口与"未提供 key 的兜底"无关。
 * webhook extract 模式下窗口期移入抽取面板并置于 fallback 之前,避免被误读为
 * "落空路径的窗口";windowExtractTip / fallbackTip 一并声明各自作用域。
 * 所有说明文字统一收敛到标题旁的悬停提示(HintTip),控件下方不渲染内联小字。
 */
import type { ConversationStrategyPatch } from '@/service/use-tools'
import { Button } from '@langgenius/dify-ui/button'
import { Input } from '@langgenius/dify-ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@langgenius/dify-ui/popover'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectItemText,
  SelectTrigger,
} from '@langgenius/dify-ui/select'
import * as React from 'react'
import { useTranslation } from 'react-i18next'

export type ConversationMode = 'none' | 'trigger' | 'extract'

export type ConversationStrategyValue = {
  mode: ConversationMode
  extractor: NonNullable<ConversationStrategyPatch['conversation_key_extractor']>
  continuityWindow: number | null
}

type EditorProps = {
  triggerType: 'trigger-webhook' | 'trigger-schedule' | 'trigger-plugin'
  value: ConversationStrategyValue
  onChange: (next: ConversationStrategyValue) => void
}

const DEFAULT_EXTRACTOR: NonNullable<ConversationStrategyPatch['conversation_key_extractor']> = {
  sources: [],
  fallback: 'new_session',
}

const DEFAULT_WINDOW_SECONDS = 1800

/** 从 AppTrigger 行还原出编辑器初始值。 */
export function conversationStrategyFromTrigger(trigger: {
  conversation_key_mode?: string | null
  conversation_key_extractor?: ConversationStrategyPatch['conversation_key_extractor'] | null
  continuity_window_seconds?: number | null
}): ConversationStrategyValue {
  const mode: ConversationMode =
    trigger.conversation_key_mode === 'trigger' || trigger.conversation_key_mode === 'extract'
      ? trigger.conversation_key_mode
      : 'none'
  return {
    mode,
    extractor: trigger.conversation_key_extractor ?? structuredClone(DEFAULT_EXTRACTOR),
    continuityWindow: trigger.continuity_window_seconds ?? null,
  }
}

/** 把编辑器当前值序列化成 ConversationStrategyPatch(交给 PUT body 用)。 */
export function conversationStrategyToPatch(
  triggerType: EditorProps['triggerType'],
  value: ConversationStrategyValue,
): ConversationStrategyPatch {
  const patch: ConversationStrategyPatch = {}
  patch.conversation_key_mode = value.mode
  if (value.mode === 'extract' && triggerType === 'trigger-webhook') {
    // 过滤掉空 source(没填 path/name 的);template 仅在 ≥2 个有效 source 时才有意义
    const sources = value.extractor.sources.filter((s) => {
      if (s.type === 'body') return !!(s.path && s.path.trim())
      return !!(s.name && s.name.trim())
    })
    const cleaned: NonNullable<ConversationStrategyPatch['conversation_key_extractor']> = {
      sources,
      fallback: value.extractor.fallback ?? 'new_session',
    }
    const tpl = value.extractor.template?.trim()
    if (sources.length >= 2 && tpl) cleaned.template = tpl
    patch.conversation_key_extractor = cleaned
  } else {
    // 兜底分支:mode ≠ extract(显式清空残留);或 mode = extract 但 trigger 不支持
    // extractor(schedule/plugin),此时也清空避免脏数据残留。
    patch.conversation_key_extractor = null
  }
  if (value.continuityWindow && value.continuityWindow > 0)
    patch.continuity_window_seconds = value.continuityWindow
  else patch.continuity_window_seconds = null
  return patch
}

type SourceRow = NonNullable<
  ConversationStrategyPatch['conversation_key_extractor']
>['sources'][number]

/** python sdk 示例 — 与 api/core/plugin/entities/request.py::TriggerConversation 同步,改动需手工同步俩处。 */
const PLUGIN_PROTOCOL_CODE = `conversation = TriggerConversation(
    key="issue:42",        # 必填: 会话锚点, 粒度由 plugin 定
    continue_hint=True,    # 可选: False = 强制每次新建
)` as const

/** 标题旁的悬停说明:统一承载原本内联在控件下方的小字提示。 */
function HintTip({ content, ariaLabel }: { content: React.ReactNode; ariaLabel: string }) {
  return (
    <Popover>
      <PopoverTrigger
        openOnHover
        aria-label={ariaLabel}
        render={
          <button
            type="button"
            className="inline-flex items-center text-text-tertiary transition-colors outline-none hover:text-text-secondary focus-visible:text-text-secondary"
          />
        }
      >
        <span aria-hidden className="i-ri-information-line size-3.5" />
      </PopoverTrigger>
      <PopoverContent
        placement="right"
        popupClassName="max-w-xs rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg p-3 shadow-lg"
      >
        <div className="text-xs leading-relaxed text-text-secondary">{content}</div>
      </PopoverContent>
    </Popover>
  )
}

/** plugin trigger 专属的协议参考 popover;开发者在配置页就能翻到接口契约。 */
function PluginProtocolTip() {
  const { t } = useTranslation()
  return (
    <Popover>
      <PopoverTrigger
        openOnHover
        aria-label={t(($) => $['overview.triggerInfo.continuity.pluginProtocolAria'], {
          ns: 'appOverview',
        })}
        render={
          <button
            type="button"
            className="inline-flex items-center text-text-tertiary transition-colors outline-none hover:text-text-secondary focus-visible:text-text-secondary"
          />
        }
      >
        <span aria-hidden className="i-ri-information-line size-3.5" />
      </PopoverTrigger>
      <PopoverContent
        placement="right"
        popupClassName="max-w-md rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg p-4 shadow-lg"
      >
        <div className="flex flex-col gap-2 text-xs text-text-secondary">
          <div className="system-xs-semibold text-text-primary">
            {t(($) => $['overview.triggerInfo.continuity.pluginProtocolTitle'], {
              ns: 'appOverview',
            })}
          </div>
          <pre className="overflow-x-auto rounded-md bg-components-input-bg-normal p-2 font-mono text-[11px] leading-snug text-text-secondary">
            {PLUGIN_PROTOCOL_CODE}
          </pre>
          <div>
            <div className="system-xs-semibold text-text-primary">
              {t(($) => $['overview.triggerInfo.continuity.pluginProtocolBehaviorHeading'], {
                ns: 'appOverview',
              })}
            </div>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              <li>
                {t(($) => $['overview.triggerInfo.continuity.pluginProtocolBehaviorResume'], {
                  ns: 'appOverview',
                })}
              </li>
              <li>
                {t(($) => $['overview.triggerInfo.continuity.pluginProtocolBehaviorSkip'], {
                  ns: 'appOverview',
                })}
              </li>
              <li>
                {t(($) => $['overview.triggerInfo.continuity.pluginProtocolBehaviorNone'], {
                  ns: 'appOverview',
                })}
              </li>
            </ul>
          </div>
          <div>
            <div className="system-xs-semibold text-text-primary">
              {t(($) => $['overview.triggerInfo.continuity.pluginProtocolNamespaceHeading'], {
                ns: 'appOverview',
              })}
            </div>
            <div className="mt-1 font-mono text-[11px] text-text-secondary">
              {'{provider}::{trigger_id}::{key}'}
            </div>
            <div className="mt-0.5 text-text-tertiary">
              {t(($) => $['overview.triggerInfo.continuity.pluginProtocolNamespaceDesc'], {
                ns: 'appOverview',
              })}
            </div>
          </div>
        </div>
      </PopoverContent>
    </Popover>
  )
}

export function ConversationStrategyEditor({ triggerType, value, onChange }: EditorProps) {
  const { t } = useTranslation()
  // plugin 源不允许按字段分对话(没有 webhook payload 上下文);plugin 自治靠 TriggerConversation
  const allowExtract = triggerType === 'trigger-webhook'

  const windowInput = value.continuityWindow ?? DEFAULT_WINDOW_SECONDS

  const setMode = (mode: ConversationMode) => {
    if (mode === value.mode) return
    onChange({ ...value, mode })
  }

  const setWindow = (raw: string) => {
    const n = Number.parseInt(raw, 10)
    onChange({ ...value, continuityWindow: Number.isFinite(n) && n > 0 ? n : null })
  }

  const setExtractor = (next: ConversationStrategyValue['extractor']) =>
    onChange({ ...value, extractor: next })

  /**
   * template 自动填充规则:
   * - sources < 2 → 清空(单 source 用不上拼接)
   * - template 为空 → 填默认拼接 `{1}:{2}:...`
   * - template 是"纯默认形态"(只含 {N}: 分隔符)→ 重写为当前 sources 数量的默认拼接
   * - 其他(用户手动改过)→ 保留
   */
  const autoExtendTemplate = (
    sources: SourceRow[],
    currentTpl: string | undefined,
  ): string | undefined => {
    if (sources.length < 2) return undefined
    const defaultTpl = Array.from({ length: sources.length }, (_, i) => `{${i + 1}}`).join(':')
    if (!currentTpl || currentTpl.trim() === '') return defaultTpl
    const isDefaultForm = /^\{\d+\}(:\{\d+\})*$/.test(currentTpl.trim())
    return isDefaultForm ? defaultTpl : currentTpl
  }

  const addSource = () => {
    const nextSources = [...value.extractor.sources, { type: 'body' as const, path: '' }]
    setExtractor({
      ...value.extractor,
      sources: nextSources,
      template: autoExtendTemplate(nextSources, value.extractor.template),
    })
  }

  const updateSource = (idx: number, patch: Partial<SourceRow>) => {
    const next = value.extractor.sources.slice()
    const prev = next[idx]
    if (!prev) return
    const merged: SourceRow = {
      type: (patch.type ?? prev.type) as SourceRow['type'],
    }
    if ('path' in patch || prev.path !== undefined) merged.path = patch.path ?? prev.path
    if ('name' in patch || prev.name !== undefined) merged.name = patch.name ?? prev.name
    next[idx] = merged
    setExtractor({ ...value.extractor, sources: next })
  }

  const removeSource = (idx: number) => {
    const next = value.extractor.sources.slice()
    next.splice(idx, 1)
    setExtractor({
      ...value.extractor,
      sources: next,
      template: autoExtendTemplate(next, value.extractor.template),
    })
  }

  const setFallback = (fb: string | null) =>
    setExtractor({
      ...value.extractor,
      fallback: (fb === 'trigger' ? 'trigger' : 'new_session') as 'trigger' | 'new_session',
    })

  const setTemplate = (tpl: string) => setExtractor({ ...value.extractor, template: tpl })

  /** extract 模式:窗口期移入抽取面板(置于 fallback 之上),否则默认渲染在表单末尾。 */
  const isExtractMode = allowExtract && value.mode === 'extract'
  const showWindow = value.mode !== 'none' || triggerType === 'trigger-plugin'

  /** 「会话策略」标题旁的说明:按当前 mode 给出该模式的语义。plugin 走 PluginProtocolTip,不用此文案。 */
  const modeTipText = (): string => {
    if (value.mode === 'trigger')
      return t(($) => $['overview.triggerInfo.continuity.modeTriggerTip'], { ns: 'appOverview' })
    if (value.mode === 'extract')
      return t(($) => $['overview.triggerInfo.continuity.modeExtractTip'], { ns: 'appOverview' })
    return t(($) => $['overview.triggerInfo.continuity.modeNoneTip'], { ns: 'appOverview' })
  }

  /** 窗口期 tip 按 source 分流,把"它管哪条路的续跑"写在窗上。 */
  const windowTipText = (): string => {
    if (triggerType === 'trigger-plugin')
      return t(($) => $['overview.triggerInfo.continuity.windowPluginTip'], { ns: 'appOverview' })
    if (isExtractMode)
      return (value.extractor.fallback ?? 'new_session') === 'trigger'
        ? t(($) => $['overview.triggerInfo.continuity.windowExtractTriggerTip'], {
            ns: 'appOverview',
          })
        : t(($) => $['overview.triggerInfo.continuity.windowExtractTip'], { ns: 'appOverview' })
    return t(($) => $['overview.triggerInfo.continuity.windowTip'], { ns: 'appOverview' })
  }

  const windowEditor = showWindow ? (
    <div className="flex flex-col gap-1">
      <label className="flex items-center gap-1 text-xs font-medium text-text-tertiary">
        {t(($) => $['overview.triggerInfo.continuity.windowLabel'], { ns: 'appOverview' })}
        <HintTip
          ariaLabel={t(($) => $['overview.triggerInfo.continuity.windowLabel'], {
            ns: 'appOverview',
          })}
          content={windowTipText()}
        />
      </label>
      <Input
        type="number"
        min={1}
        value={String(windowInput)}
        onChange={(e) => setWindow(e.target.value)}
        placeholder={t(($) => $['overview.triggerInfo.continuity.windowPlaceholder'], {
          ns: 'appOverview',
        })}
      />
    </div>
  ) : null

  return (
    <div className="flex flex-col gap-2 border-t border-divider-subtle pt-4">
      <label className="flex items-center gap-1 text-xs font-medium text-text-tertiary">
        {t(($) => $['overview.triggerInfo.continuity.conversationStrategy'], { ns: 'appOverview' })}
        {triggerType === 'trigger-plugin' ? (
          <PluginProtocolTip />
        ) : (
          <HintTip
            ariaLabel={t(($) => $['overview.triggerInfo.continuity.conversationStrategy'], {
              ns: 'appOverview',
            })}
            content={modeTipText()}
          />
        )}
      </label>

      {/*
        plugin 触发器专属:Select label / tip 都换成"由插件决定 + 兜底"叙事,
        把"插件自治优先"在 label 层直接说出来,避免分开两行产生决策权混淆。
      */}
      <Select value={value.mode} onValueChange={(v) => setMode((v as ConversationMode) ?? 'none')}>
        <SelectTrigger className="w-full">
          {triggerType === 'trigger-plugin'
            ? value.mode === 'trigger'
              ? t(($) => $['overview.triggerInfo.continuity.modeTriggerPluginLabel'], {
                  ns: 'appOverview',
                })
              : t(($) => $['overview.triggerInfo.continuity.modeNonePluginLabel'], {
                  ns: 'appOverview',
                })
            : value.mode === 'trigger'
              ? t(($) => $['overview.triggerInfo.continuity.modeTrigger'], { ns: 'appOverview' })
              : value.mode === 'extract'
                ? t(($) => $['overview.triggerInfo.continuity.modeExtract'], { ns: 'appOverview' })
                : t(($) => $['overview.triggerInfo.continuity.modeNone'], { ns: 'appOverview' })}
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="none">
            <SelectItemText>
              {triggerType === 'trigger-plugin'
                ? t(($) => $['overview.triggerInfo.continuity.modeNonePluginLabel'], {
                    ns: 'appOverview',
                  })
                : t(($) => $['overview.triggerInfo.continuity.modeNone'], { ns: 'appOverview' })}
            </SelectItemText>
          </SelectItem>
          <SelectItem value="trigger">
            <SelectItemText>
              {triggerType === 'trigger-plugin'
                ? t(($) => $['overview.triggerInfo.continuity.modeTriggerPluginLabel'], {
                    ns: 'appOverview',
                  })
                : t(($) => $['overview.triggerInfo.continuity.modeTrigger'], { ns: 'appOverview' })}
            </SelectItemText>
          </SelectItem>
          {allowExtract && (
            <SelectItem value="extract">
              <SelectItemText>
                {t(($) => $['overview.triggerInfo.continuity.modeExtract'], { ns: 'appOverview' })}
              </SelectItemText>
            </SelectItem>
          )}
        </SelectContent>
      </Select>

      {allowExtract && value.mode === 'extract' && (
        <div className="flex flex-col gap-3 rounded-lg border border-divider-subtle p-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-text-tertiary">
              {t(($) => $['overview.triggerInfo.continuity.extractSources'], { ns: 'appOverview' })}
            </span>
            <Button variant="ghost" size="small" onClick={addSource}>
              {t(($) => $['overview.triggerInfo.continuity.extractAddSource'], {
                ns: 'appOverview',
              })}
            </Button>
          </div>

          {value.extractor.sources.map((source, idx) => (
            <div key={idx} className="flex items-start gap-2">
              <Select
                value={source.type}
                onValueChange={(v) => updateSource(idx, { type: v as SourceRow['type'] })}
              >
                <SelectTrigger className="w-32">
                  {t(($) => $[`overview.triggerInfo.continuity.extractSourceType.${source.type}`], {
                    ns: 'appOverview',
                  })}
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="body">
                    <SelectItemText>
                      {t(($) => $['overview.triggerInfo.continuity.extractSourceType.body'], {
                        ns: 'appOverview',
                      })}
                    </SelectItemText>
                  </SelectItem>
                  <SelectItem value="query">
                    <SelectItemText>
                      {t(($) => $['overview.triggerInfo.continuity.extractSourceType.query'], {
                        ns: 'appOverview',
                      })}
                    </SelectItemText>
                  </SelectItem>
                  <SelectItem value="header">
                    <SelectItemText>
                      {t(($) => $['overview.triggerInfo.continuity.extractSourceType.header'], {
                        ns: 'appOverview',
                      })}
                    </SelectItemText>
                  </SelectItem>
                </SelectContent>
              </Select>

              {source.type === 'body' ? (
                <Input
                  className="flex-1"
                  value={source.path ?? ''}
                  onChange={(e) => updateSource(idx, { path: e.target.value })}
                  placeholder={t(
                    ($) => $['overview.triggerInfo.continuity.extractPathPlaceholder'],
                    { ns: 'appOverview' },
                  )}
                />
              ) : (
                <Input
                  className="flex-1"
                  value={source.name ?? ''}
                  onChange={(e) => updateSource(idx, { name: e.target.value })}
                  placeholder={t(
                    ($) => $['overview.triggerInfo.continuity.extractNamePlaceholder'],
                    { ns: 'appOverview' },
                  )}
                />
              )}

              <Button
                variant="ghost"
                size="small"
                aria-label="remove"
                onClick={() => removeSource(idx)}
              >
                <span aria-hidden className="i-ri-delete-bin-line size-4" />
              </Button>
            </div>
          ))}

          {value.extractor.sources.length >= 2 && (
            <div className="flex flex-col gap-1">
              <label className="flex items-center gap-1 text-xs font-medium text-text-tertiary">
                {t(($) => $['overview.triggerInfo.continuity.extractTemplateLabel'], {
                  ns: 'appOverview',
                })}
                <HintTip
                  ariaLabel={t(($) => $['overview.triggerInfo.continuity.extractTemplateLabel'], {
                    ns: 'appOverview',
                  })}
                  content={t(($) => $['overview.triggerInfo.continuity.extractTemplateTip'], {
                    ns: 'appOverview',
                  })}
                />
              </label>
              <Input
                value={value.extractor.template ?? ''}
                onChange={(e) => setTemplate(e.target.value)}
                placeholder={t(
                  ($) => $['overview.triggerInfo.continuity.extractTemplatePlaceholder'],
                  { ns: 'appOverview' },
                )}
              />
            </div>
          )}

          {/* 窗口期置于 fallback 之上:它管"命中分线"的续跑,落空去向由下方「全部落空时」决定 */}
          {windowEditor}

          <div className="flex items-center gap-2">
            <span className="flex items-center gap-1 text-xs text-text-tertiary">
              {t(($) => $['overview.triggerInfo.continuity.extractFallback'], {
                ns: 'appOverview',
              })}
              <HintTip
                ariaLabel={t(($) => $['overview.triggerInfo.continuity.extractFallback'], {
                  ns: 'appOverview',
                })}
                content={t(($) => $['overview.triggerInfo.continuity.fallbackTip'], {
                  ns: 'appOverview',
                })}
              />
            </span>
            <Select value={value.extractor.fallback ?? 'new_session'} onValueChange={setFallback}>
              <SelectTrigger className="w-56">
                {(value.extractor.fallback ?? 'new_session') === 'trigger'
                  ? t(($) => $['overview.triggerInfo.continuity.fallbackTrigger'], {
                      ns: 'appOverview',
                    })
                  : t(($) => $['overview.triggerInfo.continuity.fallbackNewSession'], {
                      ns: 'appOverview',
                    })}
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="trigger">
                  <SelectItemText>
                    {t(($) => $['overview.triggerInfo.continuity.fallbackTrigger'], {
                      ns: 'appOverview',
                    })}
                  </SelectItemText>
                </SelectItem>
                <SelectItem value="new_session">
                  <SelectItemText>
                    {t(($) => $['overview.triggerInfo.continuity.fallbackNewSession'], {
                      ns: 'appOverview',
                    })}
                  </SelectItemText>
                </SelectItem>
              </SelectContent>
            </Select>
          </div>
        </div>
      )}

      {/* extract 模式下窗口期已移入抽取面板;其余模式(含 plugin)在表单末尾渲染 */}
      {!isExtractMode && windowEditor}
    </div>
  )
}
