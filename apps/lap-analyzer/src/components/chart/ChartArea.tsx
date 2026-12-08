import { useState } from "react";
import { TrackProgressBar } from "./TrackProgressBar";
import { ChartLaneList } from "./ChartLaneList";
import { MapPanel } from "../map/MapPanel";

interface ChartAreaProps {
  fileError: string | null;
  onDismissFileError: () => void;
}

// Composes the chart area's pieces. Owns the shared crosshair position --
// TrackProgressBar's cursor marker, every ChartLane and the map's cursor dots
// need the same value, and ChartArea is their lowest common ancestor.
export function ChartArea({ fileError, onDismissFileError }: ChartAreaProps) {
  const [crosshairPosition, setCrosshairPosition] = useState<number | null>(null);

  return (
    <div className="flex items-start">
      <div className="min-w-0 flex-1">
        {/* Pinned to the top of Layout's scrollable <main> so the progress bar
            and any file error stay visible while the lanes below scroll. */}
        <div className="sticky top-0 z-20 bg-chart-surface">
          <TrackProgressBar crosshairPosition={crosshairPosition} />
          {fileError !== null && (
            <div role="alert" className="flex items-start gap-3 border-b border-tone-800/70 bg-red-950/30 px-3 py-2 text-sm text-red-300">
              <span className="min-w-0 flex-1 break-words">{fileError}</span>
              <button type="button" onClick={onDismissFileError} className="rounded-md bg-tone-800 px-2 py-0.5 text-xs text-tone-100 hover:bg-tone-700">
                Dismiss
              </button>
            </div>
          )}
        </div>
        <ChartLaneList
          crosshairPosition={crosshairPosition}
          onCrosshairMove={setCrosshairPosition}
          hideSelectPrompt={fileError !== null}
        />
      </div>
      <MapPanel crosshairPosition={crosshairPosition} />
    </div>
  );
}
