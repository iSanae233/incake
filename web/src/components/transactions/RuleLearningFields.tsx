import { useI18n } from "../../i18n"
import { Input } from '../ui/input'
import { RulePreview } from '../RulePreview'

 
export function RuleLearningFields({ teach, keyword, ruleTarget, allowed, disabled, error, month, groupId, queueRev, onToggle, onKeyword }: {
 teach: boolean; keyword: string; ruleTarget: string; allowed: boolean; disabled: boolean; error: string | null; month: string; groupId: string; queueRev: string; onToggle: (enabled: boolean) => void; onKeyword: (keyword: string) => void
}) {
  const { t: uiText } = useI18n()

  return (<div>
                    {





}
                    {(() => {
                      const target = ruleTarget
                      return (
                        <div className="mt-3">
                          <label className="flex cursor-pointer items-center gap-2 text-min text-ink-2">
                            <input
                              type="checkbox"
                              className="size-3.5 accent-bright"
                              checked={teach}
                              disabled={disabled || !allowed}
                              onChange={event => onToggle(event.target.checked)}
                            />
                            {uiText("以后按关键词自动分类", "Auto-categorize by keyword in future")}
                          </label>
                          {error && (
                            <p className="mt-1.5 mb-0 text-tiny leading-notes text-neg">
                              {error}
                            </p>
                          )}
                          {teach && (
                            <div className="mt-2 flex flex-wrap items-center gap-2">
                              <Input
                                size="compact"
                                className="w-52"
                                value={keyword}
                                disabled={disabled || !allowed}
                                placeholder={uiText("关键词", "Keywords")}
                                onChange={event => onKeyword(event.target.value)}
                              />
                              <span className="text-tiny text-ink-3">{uiText("随本次确认一起保存", "Save with this decision")}</span>
                              {!target && (
                                <span className="text-tiny text-ink-3">{uiText("先挑一个类别", "Choose a category first")}</span>
                              )}
                            </div>
                          )}
                          {teach && allowed && (
                            <RulePreview
                              key={`${groupId}:${queueRev}`}
                              month={month}
                              keywords={[keyword]}
                              account={target}
                              excludeId={groupId}
                            />
                          )}
                        </div>
                      )
                    })()}
                  </div>
  )
}
