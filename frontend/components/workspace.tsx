"use client";

import { useState } from "react";
import { DatasetList } from "@/components/dataset-list";
import { DatasetView } from "@/components/dataset-view";
import { ErrorState, LoadingState } from "@/components/states";
import { UploadPanel } from "@/components/upload-panel";
import type { DatasetList as Datasets } from "@/lib/api";
import { useApi } from "@/lib/use-api";

export function Workspace() {
  const { data, error, reload } = useApi<Datasets>("/api/datasets");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const show = (id: string) => {
    setSelectedId(id);
    reload();
  };
  const datasets = data?.datasets;
  const selected = datasets?.find((d) => d.id === selectedId) ?? datasets?.[0];
  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <nav
        aria-label="Datasets"
        className="space-y-6 border-b p-4 md:w-72 md:shrink-0 md:border-r md:border-b-0"
      >
        <p className="px-1 font-semibold">Auto-BI Copilot</p>
        <UploadPanel onUploaded={show} />
        {error ? (
          <ErrorState title="Could not load datasets" message={error} onRetry={reload} />
        ) : !datasets ? (
          <LoadingState label="Loading datasets" rows={3} />
        ) : (
          <DatasetList
            datasets={datasets}
            selectedId={selected?.id}
            onSelect={setSelectedId}
            onDeleted={reload}
          />
        )}
      </nav>
      {selected ? (
        <DatasetView key={selected.id} dataset={selected} onCreated={show} />
      ) : (
        <main className="flex flex-1 items-center justify-center p-6">
          {datasets && (
            <div className="max-w-sm text-center">
              <h1 className="text-lg font-semibold">Upload a dataset to start</h1>
              <p className="text-muted-foreground mt-1 text-sm">
                You will see its columns, a sample of its rows and any quality problems.
              </p>
            </div>
          )}
        </main>
      )}
    </div>
  );
}
