import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { Workspace } from "@/components/workspace";
import detail from "../../docs/contract/sample_dataset_detail.json";
import preview from "../../docs/contract/sample_preview.json";
import profile from "../../docs/contract/sample_profile.json";

// Responses come from the recorded contract samples, so these tests break if the
// UI and the documented API drift apart.
type Reply = { status?: number; body?: unknown } | "offline" | "pending";

function mockApi(overrides: Record<string, Reply> = {}) {
  const id = detail.metadata.id;
  const replies: Record<string, Reply> = {
    "GET /api/datasets": { body: { datasets: [detail.metadata] } },
    [`GET /api/datasets/${id}`]: { body: detail },
    [`GET /api/datasets/${id}/profile`]: { body: profile },
    [`GET /api/datasets/${id}/preview`]: { body: preview },
    ...overrides,
  };
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${new URL(url).pathname}`;
    const reply = replies[key];
    if (reply === undefined) throw new Error(`Unexpected request: ${key}`);
    if (reply === "offline") throw new TypeError("Failed to fetch");
    if (reply === "pending") return new Promise<Response>(() => {});
    const status = reply.status ?? 200;
    return new Response(status === 204 ? null : JSON.stringify(reply.body), { status });
  });
  vi.stubGlobal("fetch", fetchMock);
  return { replies, fetchMock, id };
}

const failure = (status: number, message: string) => ({
  status,
  body: { error: { code: "x", message } },
});

test("shows a loading state while datasets load", () => {
  mockApi({ "GET /api/datasets": "pending" });
  render(<Workspace />);
  expect(screen.getByRole("status")).toHaveTextContent("Loading datasets");
});

test("shows an empty state when there are no datasets", async () => {
  mockApi({ "GET /api/datasets": { body: { datasets: [] } } });
  render(<Workspace />);
  expect(await screen.findByText("Upload a dataset to start")).toBeVisible();
  expect(screen.getByText("No datasets yet.")).toBeVisible();
});

test("explains when the backend is unreachable, and recovers on retry", async () => {
  const { replies, id } = mockApi({ "GET /api/datasets": "offline" });
  render(<Workspace />);
  expect(await screen.findByRole("alert")).toHaveTextContent("No response from the backend");
  replies["GET /api/datasets"] = { body: { datasets: [{ ...detail.metadata, id }] } };
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("heading", { name: "orders.csv" })).toBeVisible();
});

test("shows schema, quality and masked columns from the contract samples", async () => {
  mockApi();
  render(<Workspace />);
  expect(await screen.findByTestId("quality-score")).toHaveTextContent(
    `${Math.round(profile.quality_score)} / 100`,
  );
  const email = (await screen.findByText("customer_email", { selector: "td span" })).closest("tr")!;
  expect(within(email).getByText("Personal data, masked")).toBeVisible();
  const critical = screen.getByRole("region", { name: "Critical issues" });
  expect(critical).toHaveTextContent("Identifier column is not unique.");
});

test("shows preview rows and marks missing values", async () => {
  const { id } = mockApi();
  mockApi({
    [`GET /api/datasets/${id}/preview`]: { body: { ...preview, rows: [["1", null]] } },
  });
  render(<Workspace />);
  await userEvent.click(await screen.findByRole("tab", { name: "Preview" }));
  expect(await screen.findByText("empty")).toBeVisible();
  expect(screen.getByText("Rows 1 to 50 of 500")).toBeVisible();
});

test("pages through the preview", async () => {
  const { fetchMock } = mockApi();
  render(<Workspace />);
  await userEvent.click(await screen.findByRole("tab", { name: "Preview" }));
  expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
  await userEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(await screen.findByText("Rows 51 to 100 of 500")).toBeVisible();
  expect(fetchMock.mock.lastCall![0]).toContain("offset=50");
});

test("a failed profile does not hide the schema", async () => {
  const { id } = mockApi();
  mockApi({ [`GET /api/datasets/${id}/profile`]: failure(500, "Profiling failed.") });
  render(<Workspace />);
  expect(await screen.findByText("Quality check failed")).toBeVisible();
  expect(await screen.findByText("customer_email")).toBeVisible();
});

test("shows the backend's reason when an upload is rejected", async () => {
  mockApi({ "POST /api/datasets": failure(422, "CSV file is empty.") });
  render(<Workspace />);
  await userEvent.upload(screen.getByLabelText("Dataset file"), new File([""], "a.csv"));
  expect(await screen.findByText("CSV file is empty.")).toBeVisible();
});

test("deletes only after confirmation", async () => {
  const { replies, fetchMock, id } = mockApi();
  replies[`DELETE /api/datasets/${id}`] = { status: 204 };
  const deletes = () => fetchMock.mock.calls.filter(([, init]) => init?.method === "DELETE");
  render(<Workspace />);
  await userEvent.click(await screen.findByRole("button", { name: "Delete orders.csv" }));
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(deletes()).toHaveLength(0);
  replies["GET /api/datasets"] = { body: { datasets: [] } };
  await userEvent.click(screen.getByRole("button", { name: "Delete orders.csv" }));
  await userEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
  expect(await screen.findByText("No datasets yet.")).toBeVisible();
  expect(deletes()).toHaveLength(1);
});

test("renders names and cells from the data as plain text (G17)", async () => {
  const html = "<img src=x onerror=alert(1)>";
  const { id } = mockApi();
  mockApi({
    "GET /api/datasets": { body: { datasets: [{ ...detail.metadata, display_name: html }] } },
    [`GET /api/datasets/${id}/preview`]: { body: { ...preview, columns: [html], rows: [[html]] } },
  });
  const { container } = render(<Workspace />);
  await userEvent.click(await screen.findByRole("tab", { name: "Preview" }));
  expect((await screen.findAllByText(html)).length).toBeGreaterThanOrEqual(4);
  expect(container.querySelector("img")).toBeNull();
});
