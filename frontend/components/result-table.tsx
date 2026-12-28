"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatNumber } from "@/lib/chart";
import type { Cell, QueryResult } from "@/lib/chat";
import { formatCount } from "@/lib/format";
import { cn } from "@/lib/utils";

const PAGE = 20;

function show(cell: Cell) {
  if (cell === null) return <span className="text-muted-foreground italic">empty</span>;
  return typeof cell === "number" ? formatNumber(cell) : String(cell);
}

const isNumeric = (rows: Cell[][], i: number) =>
  typeof rows.find((row) => row[i] !== null)?.[i] === "number";

export function ResultTable({ columns, rows }: Pick<QueryResult, "columns" | "rows">) {
  const [limit, setLimit] = useState(PAGE);
  if (rows.length === 0) return <p className="text-sm">The query ran, but no rows match.</p>;
  return (
    <div className="space-y-2">
      <div className="max-h-96 overflow-auto rounded-md border">
        <Table>
          <TableHeader>
            <TableRow>
              {columns.map((c, i) => (
                <TableHead
                  key={i}
                  className={cn("max-w-60 truncate", isNumeric(rows, i) && "text-right")}
                  title={c.name}
                >
                  {c.name}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.slice(0, limit).map((row, r) => (
              <TableRow key={r}>
                {row.map((cell, c) => (
                  <TableCell
                    key={c}
                    className={
                      typeof cell === "number" ? "text-right tabular-nums" : "max-w-80 truncate"
                    }
                  >
                    {show(cell)}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {rows.length > limit && (
        <Button variant="outline" size="sm" onClick={() => setLimit(rows.length)}>
          Show all {formatCount(rows.length)} rows
        </Button>
      )}
    </div>
  );
}
