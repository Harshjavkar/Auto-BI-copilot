"use client";

import { useState } from "react";
import { Chart } from "@/components/chart";
import { PinButton } from "@/components/pin-button";
import { ResultTable } from "@/components/result-table";
import { ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { Insight, InsightReport } from "@/lib/report";
import { useApi } from "@/lib/use-api";

const KIND: Record<Insight["kind"], string> = {
  trend: "Trend",
  outliers: "Unusual values",
  correlation: "Correlation",
  top_contributor: "Largest share",
  missing: "Missing values",
};

export function InsightsTab({
  datasetId,
  onPinned,
}: {
  datasetId: string;
  onPinned?: () => void;
}) {
  const computed = useApi<InsightReport>(`/api/datasets/${datasetId}/insights`);
  const [worded, setWorded] = useState<InsightReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function reword() {
    setBusy(true);
    setError(null);
    try {
      setWorded(
        await api<InsightReport>(`/api/datasets/${datasetId}/insights/explain`, { method: "POST" }),
      );
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (computed.error) {
    return (
      <ErrorState
        title="Could not calculate insights"
        message={computed.error}
        onRetry={computed.reload}
      />
    );
  }
  const report = worded ?? computed.data;
  if (!report) return <LoadingState label="Looking for insights" />;
  const several = new Set(report.insights.map((i) => i.table)).size > 1;
  return (
    <div className="space-y-6 pt-2">
      <p className="text-muted-foreground text-sm">
        Found by fixed calculations on your data, not by a language model. Columns with detected
        personal data are left out.
      </p>
      {report.limits?.map((limit) => (
        <p key={limit} className="text-sm">
          {limit}
        </p>
      ))}
      {report.insights.length === 0 ? (
        <p className="text-sm">
          Nothing stood out. No clear trend, unusual values, correlation, dominant group or missing
          data was found.
        </p>
      ) : (
        <>
          <ol className="space-y-8" aria-label="Insights">
            {report.insights.map((insight) => (
              <li key={insight.id} className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="min-w-0 text-base font-medium break-words">{insight.title}</h3>
                  <Badge variant="outline">{KIND[insight.kind]}</Badge>
                  {several && (
                    <span className="text-muted-foreground text-xs">Table {insight.table}</span>
                  )}
                </div>
                <p className="text-sm break-words">{insight.text}</p>
                {insight.text_source === "model" && (
                  <p className="text-muted-foreground text-xs break-words">
                    Worded by {report.model}. Its numbers were checked against the calculation.
                  </p>
                )}
                {insight.caveats && insight.caveats.length > 0 && (
                  <ul className="list-disc space-y-1 pl-5 text-sm" aria-label="Keep in mind">
                    {insight.caveats.map((caveat) => (
                      <li key={caveat}>{caveat}</li>
                    ))}
                  </ul>
                )}
                <Chart spec={insight.chart_spec} result={insight.data} />
                <details className="text-sm">
                  <summary className="cursor-pointer">View supporting data</summary>
                  <div className="mt-2">
                    <ResultTable columns={insight.data.columns} rows={insight.data.rows} />
                  </div>
                </details>
                <PinButton
                  datasetId={datasetId}
                  pin={{ kind: "insight", insight_id: insight.id }}
                  about={insight.title}
                  onPinned={onPinned}
                />
              </li>
            ))}
          </ol>
          <section aria-label="Wording" className="space-y-2 border-t pt-4">
            <Button variant="outline" size="sm" disabled={busy} onClick={() => void reword()}>
              {busy ? "Rewording…" : "Reword with the language model"}
            </Button>
            <p className="text-muted-foreground text-xs">
              This sends the column names and the calculated totals, averages and counts to the
              configured model provider. Rows and category names are not sent.
            </p>
            {report.notice && (
              <p role="status" className="text-sm">
                {report.notice}
              </p>
            )}
            {error && <ErrorState title="Rewording failed" message={error} />}
          </section>
        </>
      )}
    </div>
  );
}
