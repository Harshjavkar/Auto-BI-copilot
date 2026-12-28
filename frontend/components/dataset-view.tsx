"use client";

import { useState } from "react";
import { AskTab } from "@/components/ask-tab";
import { CleaningPanel } from "@/components/cleaning-panel";
import { InsightsTab } from "@/components/insights-tab";
import { PreviewTab } from "@/components/preview-tab";
import { QualityPanel } from "@/components/quality-panel";
import { ReportTab } from "@/components/report-tab";
import { SchemaTab } from "@/components/schema-tab";
import { ErrorState, LoadingState } from "@/components/states";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { Dataset, DatasetDetail, DatasetProfile } from "@/lib/api";
import { formatCount } from "@/lib/format";
import type { Report } from "@/lib/report";
import { useApi } from "@/lib/use-api";

export function DatasetView({
  dataset,
  onCreated,
}: {
  dataset: Dataset;
  /** A new dataset was made from this one. */
  onCreated: (id: string) => void;
}) {
  const detail = useApi<DatasetDetail>(`/api/datasets/${dataset.id}`);
  const profile = useApi<DatasetProfile>(`/api/datasets/${dataset.id}/profile`);
  const report = useApi<Report>(`/api/datasets/${dataset.id}/report`);
  const [tableIndex, setTableIndex] = useState(0);

  const tables = detail.data?.schema.tables;
  const table = tables?.[tableIndex];
  return (
    <div className="grid min-w-0 flex-1 lg:grid-cols-[minmax(0,1fr)_18rem]">
      <main className="min-w-0 space-y-4 p-6">
        <h1 className="truncate text-xl font-semibold" title={dataset.display_name}>
          {dataset.display_name}
        </h1>
        {detail.error ? (
          <ErrorState
            title="Could not open this dataset"
            message={detail.error}
            onRetry={detail.reload}
          />
        ) : !tables || !table ? (
          <LoadingState label="Loading dataset" rows={8} />
        ) : (
          <>
            <div className="text-muted-foreground flex flex-wrap items-center gap-3 text-sm">
              {tables.length > 1 && (
                <label className="flex items-center gap-2">
                  Table
                  <select
                    className="bg-background text-foreground max-w-60 rounded-md border px-2 py-1"
                    value={tableIndex}
                    onChange={(e) => setTableIndex(Number(e.target.value))}
                  >
                    {tables.map((t, i) => (
                      <option key={t.name} value={i}>
                        {t.name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <span>
                {formatCount(table.row_count)} rows, {formatCount(table.columns.length)} columns
              </span>
            </div>
            <Tabs defaultValue="schema">
              <TabsList>
                <TabsTrigger value="schema">Schema</TabsTrigger>
                <TabsTrigger value="preview">Preview</TabsTrigger>
                <TabsTrigger value="ask">Ask</TabsTrigger>
                <TabsTrigger value="insights">Insights</TabsTrigger>
                <TabsTrigger value="report">Report</TabsTrigger>
              </TabsList>
              <TabsContent value="schema">
                <SchemaTab
                  table={table}
                  profile={profile.data?.tables.find((t) => t.name === table.name)}
                />
              </TabsContent>
              <TabsContent value="preview">
                <PreviewTab
                  key={table.name}
                  datasetId={dataset.id}
                  table={table.name}
                  rowCount={table.row_count}
                />
              </TabsContent>
              {/* Kept mounted so answers survive a look at another tab. */}
              <TabsContent value="ask" keepMounted>
                <AskTab datasetId={dataset.id} onPinned={report.reload} />
              </TabsContent>
              <TabsContent value="insights">
                <InsightsTab datasetId={dataset.id} onPinned={report.reload} />
              </TabsContent>
              <TabsContent value="report">
                <ReportTab datasetId={dataset.id} report={report} />
              </TabsContent>
            </Tabs>
          </>
        )}
      </main>
      <aside aria-labelledby="quality-heading" className="border-t p-6 lg:border-t-0 lg:border-l">
        <h2 id="quality-heading" className="mb-3 text-sm font-medium">
          Data quality
        </h2>
        <QualityPanel datasetId={dataset.id} profile={profile} />
        {dataset.kind === "csv" && <CleaningPanel datasetId={dataset.id} onCleaned={onCreated} />}
      </aside>
    </div>
  );
}
