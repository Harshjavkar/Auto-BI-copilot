"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { buildChart } from "@/lib/chart";
import type { ChartSpec, QueryResult } from "@/lib/chat";

/** Draws a chart_spec with Plotly, which is only downloaded when the first chart appears. */
export function Chart({
  spec,
  result,
}: {
  spec: ChartSpec | null;
  result: Pick<QueryResult, "columns" | "rows">;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  const chart = useMemo(
    () => buildChart(spec, result, typeof window !== "undefined" && window.innerWidth < 640),
    [spec, result],
  );

  useEffect(() => {
    const element = box.current;
    if (!chart || !element) return;
    let stop = () => {};
    let gone = false;
    import("plotly.js-dist-min")
      .then(async ({ default: Plotly }) => {
        if (gone) return;
        await Plotly.newPlot(element, chart.data, chart.layout, {
          displayModeBar: false,
          responsive: true,
        });
        // The chart may first be drawn in a hidden tab, so follow its box, not the window.
        const observer = new ResizeObserver(() => {
          if (element.clientWidth > 0) void Plotly.Plots.resize(element);
        });
        observer.observe(element);
        stop = () => {
          observer.disconnect();
          Plotly.purge(element);
        };
        if (gone) stop();
      })
      .catch(() => {
        if (!gone) setFailed(true);
      });
    return () => {
      gone = true;
      stop();
    };
  }, [chart]);

  if (!chart) return null;
  if (failed) {
    return <p className="text-muted-foreground text-sm">The chart could not be drawn.</p>;
  }
  return (
    <figure className="min-w-0">
      <div
        ref={box}
        role="img"
        aria-label={`${chart.summary}. The table below has the values.`}
        className="w-full overflow-hidden"
        style={{ height: chart.layout.height }}
      />
      {chart.note && (
        <figcaption className="text-muted-foreground mt-1 text-xs">{chart.note}</figcaption>
      )}
    </figure>
  );
}
