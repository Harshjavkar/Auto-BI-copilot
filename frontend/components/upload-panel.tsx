"use client";

import { useRef, useState } from "react";
import { ErrorState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { uploadDataset } from "@/lib/api";
import { cn } from "@/lib/utils";

export function UploadPanel({ onUploaded }: { onUploaded: (id: string) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  async function upload(file: File | undefined) {
    if (!file || uploading) return;
    setUploading(file.name);
    setError(null);
    try {
      onUploaded((await uploadDataset(file)).id);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setUploading(null);
      if (input.current) input.current.value = ""; // let the same file be picked again
    }
  }

  return (
    <div className="space-y-3">
      <div
        className={cn(
          "rounded-lg border border-dashed p-4 text-center text-sm",
          dragging && "border-primary bg-accent",
        )}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          void upload(e.dataTransfer.files[0]);
        }}
      >
        <input
          ref={input}
          type="file"
          aria-label="Dataset file"
          accept=".csv,.db,.sqlite,.sqlite3"
          className="sr-only"
          tabIndex={-1}
          onChange={(e) => void upload(e.target.files?.[0])}
        />
        <Button disabled={uploading !== null} onClick={() => input.current?.click()}>
          {uploading ? "Uploading…" : "Upload dataset"}
        </Button>
        <p className="text-muted-foreground mt-2 text-xs break-words" aria-live="polite">
          {uploading ?? "Or drop a CSV or SQLite file here"}
        </p>
      </div>
      {error && <ErrorState title="Upload failed" message={error} />}
    </div>
  );
}
