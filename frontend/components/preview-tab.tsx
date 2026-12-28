"use client";

import { useState } from "react";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { DatasetPreview } from "@/lib/api";
import { formatCount } from "@/lib/format";
import { useApi } from "@/lib/use-api";

const PAGE_SIZE = 50;
const MAX_OFFSET = 10_000; // the backend clamps larger offsets

export function PreviewTab({
  datasetId,
  table,
  rowCount,
}: {
  datasetId: string;
  table: string;
  rowCount: number;
}) {
  const [offset, setOffset] = useState(0);
  const query = new URLSearchParams({ table, limit: `${PAGE_SIZE}`, offset: `${offset}` });
  const { data, error, reload } = useApi<DatasetPreview>(
    `/api/datasets/${datasetId}/preview?${query}`,
  );

  if (rowCount === 0) {
    return <p className="text-muted-foreground py-8 text-sm">This table has no rows.</p>;
  }
  const next = offset + PAGE_SIZE;
  return (
    <div className="space-y-3">
      {error ? (
        <ErrorState title="Preview failed" message={error} onRetry={reload} />
      ) : !data ? (
        <LoadingState label="Loading preview" rows={8} />
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              {data.columns.map((name) => (
                <TableHead key={name}>{name}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.rows.map((row, r) => (
              <TableRow key={offset + r}>
                {row.map((cell, c) => (
                  <TableCell key={c} className="max-w-80 truncate">
                    {cell ?? <span className="text-muted-foreground italic">empty</span>}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <div className="flex items-center gap-2 text-sm">
        <span className="text-muted-foreground flex-1 tabular-nums">
          Rows {formatCount(offset + 1)} to {formatCount(Math.min(next, rowCount))} of{" "}
          {formatCount(rowCount)}
          {next < rowCount && next > MAX_OFFSET && ". Preview stops here."}
        </span>
        <Button
          variant="outline"
          size="sm"
          disabled={offset === 0}
          onClick={() => setOffset(offset - PAGE_SIZE)}
        >
          Previous
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={next >= rowCount || next > MAX_OFFSET}
          onClick={() => setOffset(next)}
        >
          Next
        </Button>
      </div>
    </div>
  );
}
