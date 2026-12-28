"use client";

import { useRef, useState } from "react";
import { ErrorState } from "@/components/states";
import { Button } from "@/components/ui/button";
import type { UploadResponse } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { formatCount } from "@/lib/format";
import { send } from "@/lib/report";

type Preview = components["schemas"]["CleaningPreview"];
type Fix = Preview["fixes"][number]["fix"];

const LABELS: Record<Fix, { label: string; unit: [string, string] }> = {
  trim: { label: "Remove extra spaces", unit: ["cell", "cells"] },
  case: { label: "Use one spelling for upper and lower case", unit: ["cell", "cells"] },
  numbers: { label: "Turn number-like text into numbers", unit: ["cell", "cells"] },
  duplicates: { label: "Remove exact duplicate rows", unit: ["row", "rows"] },
};

/** Lets the user pick simple fixes, shows what each would change, and saves a new dataset. */
export function CleaningPanel({
  datasetId,
  onCleaned,
}: {
  datasetId: string;
  onCleaned: (id: string) => void;
}) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [chosen, setChosen] = useState<Fix[]>([]);
  const [busy, setBusy] = useState<"counting" | "saving" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);
  const path = `/api/datasets/${datasetId}/cleaning`;

  async function count(fixes: Fix[]) {
    const request = (latest.current += 1);
    setChosen(fixes);
    setBusy("counting");
    setError(null);
    try {
      const result = await send<Preview>("POST", `${path}/preview`, { fixes });
      if (request === latest.current) setPreview(result);
    } catch (cause) {
      if (request === latest.current) setError((cause as Error).message);
    } finally {
      if (request === latest.current) setBusy(null);
    }
  }

  async function save() {
    setBusy("saving");
    setError(null);
    try {
      const created = await send<UploadResponse>("POST", path, { fixes: chosen });
      onCleaned(created.id);
    } catch (cause) {
      setError((cause as Error).message);
      setBusy(null);
    }
  }

  const changes = preview?.fixes.some((f) => chosen.includes(f.fix) && f.count > 0);
  return (
    <section aria-labelledby="cleaning-heading" className="mt-6 space-y-3 border-t pt-4">
      <h2 id="cleaning-heading" className="text-sm font-medium">
        Clean a copy
      </h2>
      <p className="text-muted-foreground text-xs">
        Saves the result as a new dataset. Your uploaded file is not changed.
      </p>
      {!preview ? (
        <Button
          variant="outline"
          size="sm"
          disabled={busy !== null}
          onClick={() => void count([])}
        >
          {busy ? "Looking…" : "Look for fixes"}
        </Button>
      ) : (
        <>
          <ul className="space-y-3">
            {preview.fixes.map((f) => {
              const { label, unit } = LABELS[f.fix];
              return (
                <li key={f.fix} className="text-sm">
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={chosen.includes(f.fix)}
                      disabled={busy === "saving" || (f.count === 0 && !chosen.includes(f.fix))}
                      onChange={(e) =>
                        void count(
                          e.target.checked
                            ? [...chosen, f.fix]
                            : chosen.filter((other) => other !== f.fix),
                        )
                      }
                    />
                    <span className="min-w-0">
                      {label}
                      <span className="text-muted-foreground block text-xs break-words">
                        {f.count === 0
                          ? "Nothing to fix"
                          : `${formatCount(f.count)} ${unit[f.count === 1 ? 0 : 1]}`}
                        {f.columns && f.columns.length > 0 &&
                          ` in ${f.columns.map((c) => c.name).join(", ")}`}
                      </span>
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
          <p role="status" className="text-sm">
            {busy === "counting"
              ? "Counting…"
              : changes
                ? `${formatCount(preview.rows)} rows now, ${formatCount(preview.rows_after)} after.`
                : ""}
          </p>
          <Button size="sm" disabled={busy !== null || !changes} onClick={() => void save()}>
            {busy === "saving" ? "Saving…" : "Save cleaned copy"}
          </Button>
        </>
      )}
      {error && <ErrorState title="Cleaning failed" message={error} />}
    </section>
  );
}
