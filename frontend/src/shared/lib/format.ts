import type { Tone } from "@/shared/ui/ui";

export function statusTone(status: string): Tone {
  if (["completed", "closed", "passed", "ok", "resolved"].includes(status)) return "success";
  if (["failed", "assistant_unavailable", "rejected", "down"].includes(status)) return "danger";
  if (status.startsWith("waiting") || ["retrying", "not_checked", "pending"].includes(status))
    return "warning";
  return "info";
}

export function words(value: string): string {
  return value.replaceAll("_", " ");
}
