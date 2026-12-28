"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { send, type Pin } from "@/lib/report";

/** "Add to report". The backend makes the snapshot; only the id of the thing is sent. */
export function PinButton({
  datasetId,
  pin,
  label = "Add to report",
  about,
  onPinned,
}: {
  datasetId: string;
  pin: Pin;
  label?: string;
  /** What is added, for screen readers, when a page has many of these buttons. */
  about?: string;
  onPinned?: () => void;
}) {
  const [state, setState] = useState<"idle" | "adding" | "added">("idle");
  const [error, setError] = useState<string | null>(null);

  async function add() {
    setState("adding");
    setError(null);
    try {
      await send("POST", `/api/datasets/${datasetId}/report/items`, pin);
      setState("added");
      onPinned?.();
    } catch (cause) {
      setState("idle");
      setError((cause as Error).message);
    }
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-2 text-sm">
      <Button
        variant="outline"
        size="sm"
        disabled={state === "adding"}
        aria-label={about ? `${label}: ${about}` : undefined}
        onClick={() => void add()}
      >
        {label}
      </Button>
      <span role="status">
        {state === "adding" ? "Adding…" : state === "added" ? "Added. See the Report tab." : ""}
      </span>
      {error && (
        <span role="alert" className="text-destructive break-words">
          Not added: {error}
        </span>
      )}
    </span>
  );
}
