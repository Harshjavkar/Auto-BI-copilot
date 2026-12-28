import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { InsightsTab } from "@/components/insights-tab";
import { ReportTab } from "@/components/report-tab";
import type { InsightReport, Report } from "@/lib/report";
import { useApi } from "@/lib/use-api";

vi.mock("plotly.js-dist-min", () => ({
  default: { newPlot: vi.fn(async () => {}), purge: vi.fn(), Plots: { resize: vi.fn() } },
}));

const ID = "9a2e0000-0000-4000-8000-000000000001";
const insights: InsightReport = {
  dataset_id: ID,
  generated_at: "2026-12-28T10:00:00Z",
  model: null,
  notice: null,
  limits: ["Only the first 30 columns were checked."],
  insights: [
    {
      id: "abc",
      kind: "correlation",
      table: "orders",
      columns: ["a", "b"],
      title: "a and b move together",
      text: "Rows with a higher a tend to have a higher b.",
      text_source: "template",
      stats: { r: 0.8, rows: 12 },
      direction: "up",
      data: { columns: [{ name: "a", type: "X" }, { name: "b", type: "X" }], rows: [[1, 2], [3, 4]] },
      chart_spec: { type: "scatter", x: "a", y: "b" },
      caveats: ["Small sample: only 12 rows.", "Correlation does not prove that one causes the other."],
    },
  ],
};
const item = (id: string) => ({
  id,
  kind: "answer" as const,
  title: `Question ${id}`,
  text: "Counts.",
  note: "",
  sql: "SELECT 1",
  source: "Query written by m",
  caveats: [],
  chart_spec: null,
  columns: [{ name: "n", type: "X" }],
  rows: [[7]],
  row_count: 1,
  truncated: false,
  created_at: "2026-12-28T10:00:00Z",
});

let report: Report;
let calls: { key: string; body: unknown }[];
let replies: Record<string, () => Response | Promise<Response>>;

beforeEach(() => {
  report = { dataset_id: ID, title: "Report on x.csv", items: [item("one"), item("two")] };
  calls = [];
  replies = {
    [`GET /api/datasets/${ID}/insights`]: () => Response.json(insights),
    [`GET /api/datasets/${ID}/report`]: () => Response.json(report),
  };
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${new URL(url).pathname}`;
    calls.push({ key, body: init?.body ? JSON.parse(init.body as string) : undefined });
    if (!replies[key]) throw new Error(`Unexpected request: ${key}`);
    return replies[key]();
  });
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
});

const failure = (status: number, code: string, message: string) => () =>
  Response.json({ error: { code, message } }, { status });

function TestReport() {
  return <ReportTab datasetId={ID} report={useApi<Report>(`/api/datasets/${ID}/report`)} />;
}

test("an insight shows its text, caveats, chart, supporting data and limits", async () => {
  render(<InsightsTab datasetId={ID} />);
  expect(await screen.findByText(insights.insights[0].text)).toBeVisible();
  expect(screen.getByText("Small sample: only 12 rows.")).toBeVisible();
  expect(screen.getByText(/does not prove/)).toBeVisible();
  expect(screen.getByText(/Only the first 30 columns/)).toBeVisible();
  expect(screen.getByRole("img", { name: /Scatter chart/ })).toBeInTheDocument();
  await userEvent.click(screen.getByText("View supporting data"));
  expect(screen.getAllByRole("row")).toHaveLength(3);
  // Nothing is sent to a model until the user asks for it.
  expect(calls.map((c) => c.key)).toEqual([`GET /api/datasets/${ID}/insights`]);
});

test("adding an insight sends only its id, and a failure is shown", async () => {
  const pin = `POST /api/datasets/${ID}/report/items`;
  const onPinned = vi.fn();
  replies[pin] = failure(409, "report_full", "A report holds at most 50 items.");
  render(<InsightsTab datasetId={ID} onPinned={onPinned} />);
  const add = await screen.findByRole("button", { name: "Add to report: a and b move together" });
  await userEvent.click(add);
  expect(await screen.findByRole("alert")).toHaveTextContent("at most 50 items");
  expect(onPinned).not.toHaveBeenCalled();
  replies[pin] = () => Response.json(item("x"), { status: 201 });
  await userEvent.click(add);
  expect(await screen.findByText("Added. See the Report tab.")).toBeVisible();
  expect(calls.at(-1)).toEqual({ key: pin, body: { kind: "insight", insight_id: "abc" } });
  expect(onPinned).toHaveBeenCalledOnce();
});

test("rewording says what is sent, names the model and shows the notice", async () => {
  replies[`POST /api/datasets/${ID}/insights/explain`] = () =>
    Response.json({
      ...insights,
      model: "some-model",
      notice: "Standard text is shown there.",
      insights: [{ ...insights.insights[0], text: "New words.", text_source: "model" }],
    });
  render(<InsightsTab datasetId={ID} />);
  expect(await screen.findByText(/sends the column names/)).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Reword with the language model" }));
  expect(await screen.findByText("New words.")).toBeVisible();
  expect(screen.getByText(/Worded by some-model/)).toBeVisible();
  expect(screen.getByText("Standard text is shown there.")).toBeVisible();
});

test("no insights and a failed calculation have their own messages", async () => {
  const path = `GET /api/datasets/${ID}/insights`;
  replies[path] = () => Response.json({ ...insights, insights: [], limits: [] });
  const { unmount } = render(<InsightsTab datasetId={ID} />);
  expect(await screen.findByText(/Nothing stood out/)).toBeVisible();
  unmount();
  replies[path] = failure(500, "internal_error", "Internal server error");
  render(<InsightsTab datasetId={ID} />);
  expect(await screen.findByText("Could not calculate insights")).toBeVisible();
});

test("an empty report explains how to add items and offers no export", async () => {
  report.items = [];
  render(<TestReport />);
  expect(await screen.findByText("The report is empty")).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
});

test("items can be moved and removed; the ends cannot move further", async () => {
  replies["POST /api/report/items/two/move"] = () => {
    report = { ...report, items: [item("two"), item("one")] };
    return Response.json(report);
  };
  replies["DELETE /api/report/items/one"] = () => {
    report = { ...report, items: [item("two")] };
    return new Response(null, { status: 204 });
  };
  render(<TestReport />);
  expect(await screen.findByRole("button", { name: "Move up: Question one" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Move down: Question two" })).toBeDisabled();
  await userEvent.click(screen.getByRole("button", { name: "Move up: Question two" }));
  await vi.waitFor(() => {
    const titles = within(screen.getByRole("list", { name: "Report items" })).getAllByRole("heading");
    expect(titles.map((t) => t.textContent)).toEqual(["Question two", "Question one"]);
  });
  await userEvent.click(screen.getByRole("button", { name: "Remove: Question one" }));
  await vi.waitFor(() => expect(screen.queryByText("Question one")).toBeNull());
});

test("a typed note is saved before the export, and shown as the backend stored it", async () => {
  replies["PATCH /api/report/items/one"] = async () => {
    await new Promise((r) => setTimeout(r, 50));
    report = { ...report, items: [{ ...item("one"), note: "Mail [pii:email]" }, item("two")] };
    return Response.json(report.items[0]);
  };
  replies[`GET /api/datasets/${ID}/report/export.pdf`] = failure(
    503, "pdf_unavailable", "The PDF could not be made.",
  );
  render(<TestReport />);
  await userEvent.type((await screen.findAllByLabelText("Note"))[0], "Mail a@b.test");
  await userEvent.click(screen.getByRole("button", { name: "Download PDF" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("The PDF could not be made.");
  const keys = calls.map((c) => c.key);
  expect(keys.indexOf("PATCH /api/report/items/one")).toBeLessThan(
    keys.indexOf(`GET /api/datasets/${ID}/report/export.pdf`),
  );
  expect(await screen.findByDisplayValue("Mail [pii:email]")).toBeVisible();
});

test("a blank title is not saved", async () => {
  render(<TestReport />);
  const title = await screen.findByLabelText("Report title");
  await userEvent.clear(title);
  await userEvent.tab();
  expect(title).toHaveValue("Report on x.csv");
  expect(calls).toHaveLength(1);
});
