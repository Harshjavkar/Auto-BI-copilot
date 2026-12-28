"use client";

import { useState } from "react";
import { ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api, type DatasetProfile } from "@/lib/api";
import type { useApi } from "@/lib/use-api";

const SEVERITIES = [
  { key: "critical", label: "Critical", variant: "destructive" },
  { key: "warning", label: "Warning", variant: "default" },
  { key: "info", label: "Info", variant: "secondary" },
] as const;

export function QualityPanel({
  datasetId,
  profile,
}: {
  datasetId: string;
  profile: ReturnType<typeof useApi<DatasetProfile>>;
}) {
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);

  async function refresh() {
    setRefreshing(true);
    setRefreshError(null);
    try {
      await api(`/api/datasets/${datasetId}/profile/refresh`, { method: "POST" });
      profile.reload();
    } catch (cause) {
      setRefreshError((cause as Error).message);
    } finally {
      setRefreshing(false);
    }
  }

  const { data } = profile;
  if (profile.error) {
    return (
      <ErrorState title="Quality check failed" message={profile.error} onRetry={profile.reload} />
    );
  }
  if (!data) return <LoadingState label="Checking data quality" />;

  const issues = data.tables.flatMap((t) => t.issues!.map((issue) => ({ ...issue, table: t.name })));
  return (
    <div className="space-y-5">
      <div>
        <p className="text-4xl font-semibold tabular-nums" data-testid="quality-score">
          {Math.round(data.quality_score)}
          <span className="text-muted-foreground text-base font-normal"> / 100</span>
        </p>
        <Button
          variant="outline"
          size="sm"
          className="mt-3"
          disabled={refreshing}
          onClick={() => void refresh()}
        >
          {refreshing ? "Checking…" : "Check again"}
        </Button>
      </div>
      {refreshError && <ErrorState title="Check failed" message={refreshError} />}
      {data.sampled && (
        <p className="text-muted-foreground text-sm">
          This dataset is large, so some results are based on a sample.
        </p>
      )}
      {data.warnings!.map((warning) => (
        <p key={warning} className="text-sm break-words">
          {warning}
        </p>
      ))}
      {issues.length === 0 && <p className="text-sm">No quality issues found.</p>}
      {SEVERITIES.map(({ key, label, variant }) => {
        const group = issues.filter((issue) => issue.severity === key);
        if (group.length === 0) return null;
        return (
          <section key={key} aria-label={`${label} issues`}>
            <h3 className="mb-2 flex items-center gap-2 text-sm font-medium">
              {label} <Badge variant={variant}>{group.length}</Badge>
            </h3>
            <ul className="space-y-2 text-sm">
              {group.map((issue, i) => (
                <li key={i}>
                  <span className="block font-mono text-xs break-all">
                    {data.tables.length > 1 && `${issue.table}: `}
                    {issue.column ?? "whole table"}
                  </span>
                  <span className="text-muted-foreground break-words">{issue.message}</span>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
