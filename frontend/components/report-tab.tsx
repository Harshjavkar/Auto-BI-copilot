"use client";

import { useId, useRef, useState } from "react";
import { Chart } from "@/components/chart";
import { ResultTable } from "@/components/result-table";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatCount } from "@/lib/format";
import { download, send, type Report, type ReportItem } from "@/lib/report";
import type { useApi } from "@/lib/use-api";

type Run = (what: string, action: () => Promise<unknown>) => Promise<void>;

export function ReportTab({
  datasetId,
  report,
}: {
  datasetId: string;
  report: ReturnType<typeof useApi<Report>>;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<{ what: string; message: string } | null>(null);
  // One change at a time, so an export always sees the note that was just typed.
  const queue = useRef<Promise<void>>(Promise.resolve());

  const run: Run = (what, action) => {
    queue.current = queue.current.then(async () => {
      setBusy(what);
      setError(null);
      try {
        await action();
      } catch (cause) {
        setError({ what, message: (cause as Error).message });
      } finally {
        setBusy(null);
      }
    });
    return queue.current;
  };
  const change = (what: string, action: () => Promise<unknown>) =>
    run(what, async () => {
      await action();
      report.reload();
    });

  if (report.error) {
    return (
      <ErrorState
        title="Could not load the report"
        message={report.error}
        onRetry={report.reload}
      />
    );
  }
  if (!report.data) return <LoadingState label="Loading report" />;
  const { title, items } = report.data;
  if (items.length === 0) {
    return (
      <div className="text-muted-foreground space-y-1 pt-2 text-sm">
        <p className="text-foreground font-medium">The report is empty</p>
        <p>Use “Add to report” under an answer in Ask or a finding in Insights.</p>
      </div>
    );
  }
  const base = `/api/datasets/${datasetId}/report`;
  return (
    <div className="space-y-6 pt-2">
      <SavedText
        key={title}
        label="Report title"
        value={title}
        maxLength={200}
        required
        onSave={(value) =>
          change("Saving the title", () => send("PATCH", base, { title: value }))
        }
      />
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <Button
            onClick={() =>
              void run("Making the PDF", () => download(`${base}/export.pdf`, "report.pdf"))
            }
          >
            Download PDF
          </Button>
          <Button
            variant="outline"
            onClick={() =>
              void run("Making the Markdown file", () => download(`${base}/export.md`, "report.md"))
            }
          >
            Download Markdown
          </Button>
          <span role="status" className="text-sm">
            {busy && `${busy}…`}
          </span>
        </div>
        <p className="text-muted-foreground text-xs">
          Only the items below are exported. Detected personal data is masked, but detection can
          miss some. Read the report before you share it.
        </p>
        {error && <ErrorState title={`${error.what} failed`} message={error.message} />}
      </div>
      <ol className="space-y-8" aria-label="Report items">
        {items.map((item, index) => (
          <li key={item.id} className="space-y-3 border-t pt-4">
            <Item item={item} />
            <SavedText
              label="Note"
              value={item.note ?? ""}
              maxLength={2000}
              rows={2}
              onSave={(note) =>
                change("Saving the note", () =>
                  send("PATCH", `/api/report/items/${item.id}`, { note }),
                )
              }
            />
            <div className="flex flex-wrap gap-2">
              {(["up", "down"] as const).map((direction) => (
                <Button
                  key={direction}
                  variant="outline"
                  size="sm"
                  aria-label={`Move ${direction}: ${item.title}`}
                  disabled={index === (direction === "up" ? 0 : items.length - 1)}
                  onClick={() =>
                    void change("Moving the item", () =>
                      send("POST", `/api/report/items/${item.id}/move`, { direction }),
                    )
                  }
                >
                  Move {direction}
                </Button>
              ))}
              <Button
                variant="outline"
                size="sm"
                aria-label={`Remove: ${item.title}`}
                onClick={() =>
                  void change("Removing the item", () =>
                    api(`/api/report/items/${item.id}`, { method: "DELETE" }),
                  )
                }
              >
                Remove
              </Button>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

function Item({ item }: { item: ReportItem }) {
  return (
    <>
      <h3 className="text-base font-medium break-words">{item.title}</h3>
      {item.text && <p className="text-sm break-words">{item.text}</p>}
      <Chart spec={item.chart_spec} result={item} />
      {item.kind === "chart" ? (
        <p className="text-muted-foreground text-xs">Only the chart goes into the PDF.</p>
      ) : (
        <ResultTable columns={item.columns} rows={item.rows} />
      )}
      {item.truncated && (
        <p className="text-sm">
          The query matched more rows than the limit of {formatCount(item.row_count)}.
        </p>
      )}
      {item.caveats?.map((caveat) => (
        <p key={caveat} className="text-sm break-words">
          {caveat}
        </p>
      ))}
      <p className="text-muted-foreground text-xs break-words">{item.source}.</p>
    </>
  );
}

/** A text box that saves when it loses focus. */
function SavedText({
  label,
  value,
  maxLength,
  rows = 1,
  required = false,
  onSave,
}: {
  label: string;
  value: string;
  maxLength: number;
  rows?: number;
  required?: boolean;
  onSave: (value: string) => void;
}) {
  const id = useId();
  const [text, setText] = useState(value);
  // The backend may change what was typed (it masks personal data): show what it stored.
  const [stored, setStored] = useState(value);
  if (stored !== value) {
    setStored(value);
    setText(value);
  }
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="text-sm font-medium">
        {label}
      </label>
      <textarea
        id={id}
        rows={rows}
        maxLength={maxLength}
        value={text}
        className="bg-background focus-visible:ring-ring/50 focus-visible:border-ring block w-full rounded-md border px-3 py-2 text-sm outline-none focus-visible:ring-3"
        onChange={(e) => setText(e.target.value)}
        onBlur={() => {
          const next = text.trim();
          if (required && !next) setText(value);
          else if (next !== value) onSave(next);
        }}
      />
    </div>
  );
}
