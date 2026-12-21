import type { WorkThreadSummary } from "../api/workspace";

export type ThreadTimeBucket = "今天" | "昨天" | "近 7 天" | "更早";

export interface ThreadTimeGroup {
  label: ThreadTimeBucket;
  items: WorkThreadSummary[];
}

const BUCKET_ORDER: readonly ThreadTimeBucket[] = ["今天", "昨天", "近 7 天", "更早"];
const DAY_MS = 24 * 60 * 60 * 1000;

/** 按本地自然日将工作会话划分为「今天 / 昨天 / 近 7 天 / 更早」分组。 */
export function groupThreadsByTime(
  items: readonly WorkThreadSummary[],
  now: Date = new Date(),
): ThreadTimeGroup[] {
  if (items.length === 0) {
    return [];
  }
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startOfYesterday = startOfToday - DAY_MS;
  const startOfLast7Days = startOfToday - 6 * DAY_MS;

  const buckets: Record<ThreadTimeBucket, WorkThreadSummary[]> = {
    今天: [],
    昨天: [],
    "近 7 天": [],
    更早: [],
  };

  for (const item of items) {
    const parsed = Date.parse(item.updated_at);
    if (Number.isNaN(parsed) || parsed < startOfLast7Days) {
      buckets.更早.push(item);
    } else if (parsed >= startOfToday) {
      buckets.今天.push(item);
    } else if (parsed >= startOfYesterday) {
      buckets.昨天.push(item);
    } else {
      buckets["近 7 天"].push(item);
    }
  }

  return BUCKET_ORDER.filter((label) => buckets[label].length > 0).map((label) => ({
    label,
    items: buckets[label],
  }));
}
