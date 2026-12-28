import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { DatasetDetail, DatasetProfile } from "@/lib/api";
import { formatCount } from "@/lib/format";

type SchemaTable = DatasetDetail["schema"]["tables"][number];
type ProfileTable = DatasetProfile["tables"][number];

export function SchemaTab({ table, profile }: { table: SchemaTable; profile?: ProfileTable }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Column</TableHead>
          <TableHead>Stored as</TableHead>
          <TableHead>Looks like</TableHead>
          <TableHead className="text-right">Missing</TableHead>
          <TableHead className="text-right">Distinct</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {table.columns.map((column, i) => {
          // Matched by position: stored names can differ from the cleaned-up ones.
          const stats = profile?.columns[i];
          return (
            <TableRow key={column.name}>
              <TableCell className="max-w-72">
                <span className="block truncate font-medium" title={column.name}>
                  {column.name}
                </span>
                {column.original_name != null && (
                  <span className="text-muted-foreground block truncate text-xs">
                    {column.original_name === ""
                      ? "blank in file"
                      : `“${column.original_name}” in file`}
                  </span>
                )}
              </TableCell>
              <TableCell className="font-mono text-xs">{column.data_type}</TableCell>
              <TableCell>
                {stats?.semantic_type ?? "–"}{" "}
                {stats?.pii_hint && stats.pii_hint !== "none" && (
                  <Badge variant="outline">Personal data, masked</Badge>
                )}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {stats ? `${stats.null_pct.toFixed(1)}%` : "–"}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {stats ? formatCount(stats.distinct_count) : "–"}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
