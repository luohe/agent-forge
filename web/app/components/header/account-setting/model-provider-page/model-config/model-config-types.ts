/**
 * 模型类型 → i18n 标签 key 的静态映射。
 *
 * t(($) => $[key]) 的 key 需为字面量/受约束联合类型，不能直接拼模板；
 * API 返回的 model_type 是 string，先收窄到 6 类联合再取值。
 */
import type { ModelConfigModelType } from '@/service/use-model-configs'

export const MODEL_CONFIG_TYPES: ModelConfigModelType[] = [
  'llm',
  'text_embedding',
  'rerank',
  'speech2text',
  'tts',
  'moderation',
]

export type ModelConfigTypeLabelKey = `modelConfig.types.${ModelConfigModelType}`

export const MODEL_CONFIG_TYPE_LABEL_KEYS: Record<ModelConfigModelType, ModelConfigTypeLabelKey> = {
  llm: 'modelConfig.types.llm',
  text_embedding: 'modelConfig.types.text_embedding',
  rerank: 'modelConfig.types.rerank',
  speech2text: 'modelConfig.types.speech2text',
  tts: 'modelConfig.types.tts',
  moderation: 'modelConfig.types.moderation',
}

/** API 字符串收窄：未知类型兜底 llm 标签（badge 展示场景，容忍契约外值）。 */
export const modelConfigTypeLabelKey = (modelType: string): ModelConfigTypeLabelKey =>
  (MODEL_CONFIG_TYPE_LABEL_KEYS as Record<string, ModelConfigTypeLabelKey>)[modelType]
  ?? MODEL_CONFIG_TYPE_LABEL_KEYS.llm
