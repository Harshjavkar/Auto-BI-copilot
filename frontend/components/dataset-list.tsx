"use client";

import { useState } from "react";
import { ErrorState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { api, type Dataset } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import { cn } from "@/lib/utils";

export function DatasetList({
  datasets,
  selectedId,
  onSelect,
  onDeleted,
}: {
  datasets: Dataset[];
  selectedId: string | undefined;
  onSelect: (id: string) => void;
  onDeleted: () => void;
}) {
  const [confirming, setConfirming] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function remove(id: string) {
    setConfirming(null);
    setError(null);
    try {
      await api(`/api/datasets/${id}`, { method: "DELETE" });
      onDeleted();
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  if (datasets.length === 0) {
    return <p className="text-muted-foreground text-sm">No datasets yet.</p>;
  }
  return (
    <div className="space-y-3">
      {error && <ErrorState title="Delete failed" message={error} />}
      <ul className="space-y-1">
        {datasets.map((d) => (
          <li
            key={d.id}
            className={cn("rounded-md", d.id === selectedId ? "bg-accent" : "hover:bg-accent/50")}
          >
            <div className="flex items-center">
              <button
                className="min-w-0 flex-1 px-3 py-2 text-left"
                aria-current={d.id === selectedId}
                onClick={() => onSelect(d.id)}
              >
                <span className="block truncate text-sm font-medium" title={d.display_name}>
                  {d.display_name}
                </span>
                <span className="text-muted-foreground text-xs">
                  {d.kind === "csv" ? "CSV" : "SQLite"}, {formatBytes(d.size_bytes)}
                </span>
              </button>
              {confirming !== d.id && (
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={`Delete ${d.display_name}`}
                  onClick={() => setConfirming(d.id)}
                >
                  Delete
                </Button>
              )}
            </div>
            {confirming === d.id && (
              <div className="flex items-center gap-2 px-3 pb-2 text-xs">
                <span className="flex-1">Delete this dataset?</span>
                <Button variant="destructive" size="sm" onClick={() => void remove(d.id)}>
                  Yes, delete
                </Button>
                <Button variant="outline" size="sm" onClick={() => setConfirming(null)}>
                  Cancel
                </Button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
