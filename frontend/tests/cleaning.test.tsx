import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { CleaningPanel } from "@/components/cleaning-panel";

const PATH = "/api/datasets/d1/cleaning";
let sent: { path: string; fixes: string[] }[];
let save: () => Response;

beforeEach(() => {
  sent = [];
  save = () => Response.json({ id: "new" }, { status: 201 });
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const { fixes } = JSON.parse(init.body as string);
    const path = new URL(url).pathname;
    sent.push({ path, fixes });
    if (path === PATH) return save();
    const removed = fixes.includes("duplicates") ? (fixes.includes("trim") ? 5 : 1) : 0;
    return Response.json({
      rows: 1500,
      rows_after: 1500 - removed,
      fixes: [
        { fix: "trim", count: 24, columns: [{ name: "notes", count: 24 }] },
        { fix: "case", count: 0, columns: [] },
        { fix: "numbers", count: 0, columns: [] },
        { fix: "duplicates", count: fixes.includes("trim") ? 5 : 1, columns: [] },
      ],
    });
  });
});

test("shows counts first, recounts for each choice, and saves only what was picked", async () => {
  const onCleaned = vi.fn();
  render(<CleaningPanel datasetId="d1" onCleaned={onCleaned} />);
  expect(screen.getByText(/Your uploaded file is not changed/)).toBeVisible();
  expect(sent).toEqual([]);
  await userEvent.click(screen.getByRole("button", { name: "Look for fixes" }));
  expect(await screen.findByText("24 cells in notes")).toBeVisible();
  expect(screen.getByText("1 row")).toBeVisible();
  expect(screen.getByRole("button", { name: "Save cleaned copy" })).toBeDisabled();
  expect(screen.getByRole("checkbox", { name: /one spelling/ })).toBeDisabled();

  await userEvent.click(screen.getByRole("checkbox", { name: /extra spaces/ }));
  await userEvent.click(screen.getByRole("checkbox", { name: /duplicate rows/ }));
  expect(await screen.findByText("1,500 rows now, 1,495 after.")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Save cleaned copy" }));
  await vi.waitFor(() => expect(onCleaned).toHaveBeenCalledWith("new"));
  expect(sent.at(-1)).toEqual({ path: PATH, fixes: ["trim", "duplicates"] });
});

test("a failed save is shown and can be tried again", async () => {
  save = () =>
    Response.json({ error: { code: "file_too_large", message: "File exceeds 50 MB limit." } }, { status: 413 });
  render(<CleaningPanel datasetId="d1" onCleaned={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "Look for fixes" }));
  await userEvent.click(await screen.findByRole("checkbox", { name: /extra spaces/ }));
  await userEvent.click(screen.getByRole("button", { name: "Save cleaned copy" }));
  expect(await screen.findByText("File exceeds 50 MB limit.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Save cleaned copy" })).toBeEnabled();
});
