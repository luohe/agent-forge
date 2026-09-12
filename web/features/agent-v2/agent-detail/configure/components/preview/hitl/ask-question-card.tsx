import type { PendingInteraction } from '../session-command-state'
import type { ResolveInteractionBody } from '../session-transport'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { RadioGroup, RadioItem } from '@langgenius/dify-ui/radio'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { HitlCardShell } from './hitl-card-shell'
import { getAskQuestionPayload } from './payload'
import { useInteractionResponse } from './use-interaction-response'

const optionClassName =
  'flex w-full items-start gap-2.5 rounded-lg border border-components-option-card-option-border bg-components-option-card-option-bg px-3 py-2 text-left transition-colors hover:border-components-option-card-option-border-hover hover:bg-components-option-card-option-bg-hover focus-visible:ring-1 focus-visible:ring-state-accent-solid focus-visible:outline-hidden data-checked:border-[1.5px] data-checked:border-components-option-card-option-selected-border data-checked:bg-components-option-card-option-selected-bg'

export type AskQuestionCardProps = {
  interaction: PendingInteraction
  respondInteraction: (requestId: string, body: ResolveInteractionBody) => Promise<void>
}

export function AskQuestionCard({ interaction, respondInteraction }: AskQuestionCardProps) {
  const { t } = useTranslation('agentV2')
  const payload = getAskQuestionPayload(interaction)
  const response = useInteractionResponse(interaction.requestId, respondInteraction)
  const [answers, setAnswers] = useState<Record<string, string | string[]>>({})
  const [other, setOther] = useState('')

  const complete = useMemo(
    () =>
      !!payload &&
      payload.questions.every((question) => {
        const answer = answers[question.question]
        return typeof answer === 'string' ? !!answer : Array.isArray(answer) && answer.length > 0
      }),
    [answers, payload],
  )
  if (!payload) return null

  const disabled = response.submitting || response.readonly || response.failed
  const submit = () => {
    const updatedInput = complete
      ? { ...interaction.payload, answers }
      : { ...interaction.payload, response: other.trim() }
    void response.respond({ kind: 'ask_question', behavior: 'allow', updated_input: updatedInput })
  }
  const readonlyLabel =
    response.readonlyReason === 'already-resolved'
      ? t(($) => $['agentDetail.configure.preview.hitl.alreadyResolved'])
      : t(($) => $['agentDetail.configure.preview.hitl.authorityTransferred'])

  return (
    <HitlCardShell
      icon="i-ri-question-answer-line"
      eyebrow={t(($) => $['agentDetail.configure.preview.hitl.question.eyebrow'])}
      title={t(($) => $['agentDetail.configure.preview.hitl.question.title'])}
      readonly={response.readonly}
      readonlyLabel={readonlyLabel}
      errorMessage={
        response.failed ? t(($) => $['agentDetail.configure.preview.hitl.submitFailed']) : undefined
      }
      onRetry={response.failed ? response.retry : undefined}
      retryLabel={t(($) => $['agentDetail.configure.preview.hitl.retry'])}
      actions={
        <Button
          variant="primary"
          loading={response.submitting}
          disabled={disabled || (!complete && !other.trim())}
          onClick={submit}
        >
          {t(($) => $['agentDetail.configure.preview.hitl.question.submit'])}
        </Button>
      }
    >
      <div className="space-y-4">
        {payload.questions.map((question) => (
          <fieldset key={question.question} disabled={disabled} className="min-w-0">
            <legend className="mb-2 system-sm-semibold text-text-primary">{question.header}</legend>
            <p className="mb-2 body-xs-regular text-text-secondary">{question.question}</p>
            {question.multiSelect ? (
              <div className="space-y-1.5">
                {question.options.map((option) => {
                  const selected = (answers[question.question] as string[] | undefined) ?? []
                  const checked = selected.includes(option.label)
                  const optionId = `hitl-${interaction.requestId}-${question.header}-${option.label}`
                  return (
                    <label
                      key={option.label}
                      htmlFor={optionId}
                      className={optionClassName}
                      data-checked={checked || undefined}
                    >
                      <Checkbox
                        id={optionId}
                        checked={checked}
                        onCheckedChange={(next) =>
                          setAnswers((current) => ({
                            ...current,
                            [question.question]: next
                              ? [...selected, option.label]
                              : selected.filter((label) => label !== option.label),
                          }))
                        }
                      />
                      <OptionText label={option.label} description={option.description} />
                    </label>
                  )
                })}
              </div>
            ) : (
              <RadioGroup
                value={
                  typeof answers[question.question] === 'string' ? answers[question.question] : ''
                }
                onValueChange={(value) =>
                  setAnswers((current) => ({ ...current, [question.question]: value }))
                }
                className="flex-col items-stretch gap-1.5"
              >
                {question.options.map((option) => (
                  <RadioItem
                    key={option.label}
                    value={option.label}
                    nativeButton
                    render={<button type="button" className={optionClassName} />}
                  >
                    <OptionText label={option.label} description={option.description} />
                  </RadioItem>
                ))}
              </RadioGroup>
            )}
          </fieldset>
        ))}
        <div>
          <label
            className="mb-1 block system-xs-medium text-text-secondary"
            htmlFor={`hitl-other-${interaction.requestId}`}
          >
            {t(($) => $['agentDetail.configure.preview.hitl.question.other'])}
          </label>
          <textarea
            id={`hitl-other-${interaction.requestId}`}
            value={other}
            disabled={disabled}
            onChange={(event) => setOther(event.target.value)}
            placeholder={t(
              ($) => $['agentDetail.configure.preview.hitl.question.otherPlaceholder'],
            )}
            className="min-h-16 w-full resize-y rounded-lg border border-divider-regular bg-background-default px-3 py-2 body-sm-regular text-text-primary outline-hidden placeholder:text-text-quaternary focus:border-components-input-border-active"
          />
        </div>
      </div>
    </HitlCardShell>
  )
}

function OptionText({ label, description }: { label: string; description?: string }) {
  return (
    <span className="min-w-0 flex-1">
      <span className="block system-sm-medium text-text-primary">{label}</span>
      {description ? (
        <span className="mt-0.5 block body-xs-regular text-text-tertiary">{description}</span>
      ) : null}
    </span>
  )
}
