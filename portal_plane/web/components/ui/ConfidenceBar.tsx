// Confidence as a bar plus its number; colour follows the spec 05 bands, and
// the number is always printed so colour is never the only signal (spec 10 A3).
import { confidenceBand, confidenceLabel } from "@/lib/labels";

const FILLS = {
  high: { color: "teal", className: "bg-teal" },
  medium: { color: "amber", className: "bg-amber" },
  low: { color: "red", className: "bg-red" },
} as const;

export function ConfidenceBar({ score }: { score: number | null }) {
  const band = confidenceBand(score);
  return (
    <div className="flex items-center gap-2">
      {band !== "none" && score !== null && (
        <div className="h-1.5 w-16 overflow-hidden rounded-full bg-line">
          <div
            data-testid="confidence-fill"
            data-color={FILLS[band].color}
            className={`h-full ${FILLS[band].className}`}
            style={{
              width: `${Math.round(Math.min(1, Math.max(0, score)) * 100)}%`,
            }}
          />
        </div>
      )}
      <span className="text-xs text-muted">{confidenceLabel(score)}</span>
    </div>
  );
}
