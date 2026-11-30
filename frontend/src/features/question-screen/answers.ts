import type { AnswerEntry } from "@/shared/api/types";

// The screen adds "Something else" with a short text and "I am not sure" to every question.

export const OTHER = "__other__";
export const NOT_SURE = "__not_sure__";

export function toEntry(questionId: string, choice: string, text: string): AnswerEntry | null {
  if (!choice) return null;
  if (choice === NOT_SURE) return { question_id: questionId, kind: "not_sure" };
  if (choice === OTHER)
    return text.trim() ? { question_id: questionId, kind: "other", text: text.trim() } : null;
  return { question_id: questionId, kind: "choice", choice_id: choice };
}
