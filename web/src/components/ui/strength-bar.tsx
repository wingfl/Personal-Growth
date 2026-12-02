export const STRENGTH_SHADES = [
  "bg-primary/25",
  "bg-primary/45",
  "bg-primary/65",
  "bg-primary/85",
  "bg-primary",
];

export const STRENGTH_LABELS = ["参与", "独立完成常规", "独立负责复杂", "定标准/带人", "定义方向"];

/**
 * 强度 1–5 的分布：平均值会掩盖「一条 5 分 + 九条 1 分」，这里直接给出每档条数。
 * 深色 = 强度高，所以一条深色很短的条，比平均值 3 分更有信息量。
 */
export function StrengthBar({ hist, height = "h-2" }: { hist: number[]; height?: string }) {
  const counts = hist?.length === 5 ? hist : [0, 0, 0, 0, 0];
  const total = counts.reduce((sum, n) => sum + n, 0);
  if (!total) return <div className={`${height} w-full rounded-full bg-muted`} />;
  return (
    <div
      className={`flex ${height} w-full overflow-hidden rounded-full bg-muted`}
      title={`强度 1–5 各档证据条数：${counts.join(" / ")}`}
    >
      {counts.map((count, index) =>
        count ? (
          <div key={index} className={STRENGTH_SHADES[index]} style={{ width: `${(count / total) * 100}%` }} />
        ) : null,
      )}
    </div>
  );
}
