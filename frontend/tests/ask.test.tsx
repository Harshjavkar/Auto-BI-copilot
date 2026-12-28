import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { AskTab } from "@/components/ask-tab";
import { EventParser, explainError, type Answer } from "@/lib/chat";

vi.mock("plotly.js-dist-min", () => ({
  default: { newPlot: vi.fn(async () => {}), purge: vi.fn(), Plots: { resize: vi.fn() } },
}));

const DATASET = "9a2e0000-0000-4000-8000-000000000001";
const session = {
  id: "3f1c0000-0000-4000-8000-000000000001",
  dataset_id: DATASET,
  privacy_mode: "schema_only",
  sample_rows: 0,
  created_at: "2026-12-28T10:00:00Z",
};
const answer: Answer = {
  message_id: "m1",
  sql: "SELECT region, COUNT(*) AS n FROM orders GROUP BY region LIMIT 1000",
  explanation: "Counts orders per région.",
  explanation_flagged: false,
  chart_spec: { type: "bar", x: "region", y: "n" },
  result: {
    columns: [{ name: "region", type: "VARCHAR" }, { name: "n", type: "BIGINT" }],
    rows: [["North", 12], ["South", 7]],
    row_count: 2,
    truncated: false,
    elapsed_ms: 3,
    masked_columns: [],
  },
  model: "fake-model",
  attempts: 1,
};
const frame = (name: string, data: unknown) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
const RECEIVED = frame("status", { stage: "received", attempt: 0 });
const DONE = frame("done", { message_id: "m1" });
const complete = (a: Answer = answer) => RECEIVED + frame("answer", a) + DONE;

/** A response that delivers `text` in pieces of `size` bytes, then ends (or stays open). */
function stream(text: string, { size = 1 << 20, open = false } = {}) {
  const bytes = new TextEncoder().encode(text);
  return new Response(
    new ReadableStream({
      start(controller) {
        for (let i = 0; i < bytes.length; i += size) controller.enqueue(bytes.slice(i, i + size));
        if (!open) controller.close();
      },
    }),
    { headers: { "Content-Type": "text/event-stream" } },
  );
}

type Handler = (init?: RequestInit) => Response | Promise<Response>;
let sessions: (typeof session)[];
let messages: unknown[];
let reply: Handler;
let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  sessions = [];
  messages = [];
  reply = () => stream(complete());
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${new URL(url).pathname}`;
    if (key === `GET /api/datasets/${DATASET}/chat/sessions`) return Response.json({ sessions });
    if (key === `POST /api/datasets/${DATASET}/chat/sessions`) {
      sessions = [session];
      return Response.json(session, { status: 201 });
    }
    if (key === `GET /api/chat/sessions/${session.id}`) return Response.json({ session, messages });
    if (key === `DELETE /api/chat/sessions/${session.id}`) {
      sessions = [];
      return new Response(null, { status: 204 });
    }
    if (key === `POST /api/chat/sessions/${session.id}/messages`) {
      return new Promise<Response>((resolve, reject) => {
        init?.signal?.addEventListener("abort", () => reject(new DOMException("", "AbortError")));
        void Promise.resolve(reply(init)).then(resolve);
      });
    }
    throw new Error(`Unexpected request: ${key}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
});

async function ask(question = "Orders per region?") {
  render(<AskTab datasetId={DATASET} />);
  await userEvent.type(screen.getByLabelText("Your question"), question);
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
}
const posts = (path: string) =>
  fetchMock.mock.calls.filter(([url, init]) => init?.method === "POST" && url.endsWith(path));

test("events split at every byte are still parsed", () => {
  const parser = new EventParser();
  const text = complete().replaceAll("\n", "\r\n");
  const events = [...text].flatMap((ch) => parser.push(ch));
  expect(events.map((e) => e.name)).toEqual(["status", "answer", "done"]);
  expect(events[1].data).toEqual(answer);
});

test("asks in a new schema_only chat and shows text, table, chart and SQL", async () => {
  reply = () => stream(complete(), { size: 7 }); // also splits the é
  await ask();
  expect(await screen.findByText("Counts orders per région.")).toBeVisible();
  expect(screen.getByRole("cell", { name: "North" })).toBeVisible();
  expect(screen.getByRole("img", { name: /Bar chart of n by region/ })).toBeInTheDocument();
  expect(screen.getByText(answer.sql)).toBeInTheDocument();
  expect(JSON.parse(posts("/chat/sessions")[0][1].body)).toEqual({ privacy_mode: "schema_only" });
  expect(JSON.parse(posts("/messages")[0][1].body)).toEqual({ question: "Orders per region?" });
  expect(await screen.findByRole("button", { name: /^Chat, / })).toBeVisible();
});

test("says what is sent to the provider before asking, and sends samples only if chosen", async () => {
  render(<AskTab datasetId={DATASET} />);
  expect(screen.getByText(/are sent to the configured model provider/)).toBeVisible();
  const samples = screen.getByRole("checkbox", { name: /sample rows/ });
  expect(samples).not.toBeChecked();
  await userEvent.click(samples);
  await userEvent.type(screen.getByLabelText("Your question"), "Hi{Enter}");
  await screen.findByText("Counts orders per région.");
  expect(JSON.parse(posts("/chat/sessions")[0][1].body).privacy_mode).toBe("schema_plus_samples");
});

test("shows progress in plain words and can be stopped", async () => {
  reply = () => stream(RECEIVED + frame("status", { stage: "executing", attempt: 2 }), { open: true });
  await ask();
  expect(await screen.findByText(/Running the query on your data \(attempt 2\)/)).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(await screen.findByText("Stopped.")).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("a stream that ends early is an error with a retry that works", async () => {
  reply = () => stream(RECEIVED);
  await ask();
  expect(await screen.findByText("The connection was lost")).toBeVisible();
  reply = () => stream(complete());
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Counts orders per région.")).toBeVisible();
  expect(screen.queryByText("The connection was lost")).toBeNull();
  expect(posts("/chat/sessions")).toHaveLength(1);
});

test("a complete answer without the closing event is still shown", async () => {
  reply = () => stream(RECEIVED + frame("answer", answer));
  await ask();
  expect(await screen.findByText("Counts orders per région.")).toBeVisible();
});

test("an error event and a JSON error before the stream both get a clear message", async () => {
  reply = () => stream(RECEIVED + frame("error", { code: "llm_auth_error", message: "No." }) + DONE);
  await ask();
  expect(await screen.findByText("The model provider rejected the API key")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  reply = () =>
    Response.json({ error: { code: "rate_limited", message: "Slow down." } }, { status: 429 });
  await userEvent.type(screen.getByLabelText("Your question"), "Again{Enter}");
  expect(await screen.findByText("Too many questions in a short time")).toBeVisible();
});

test("every contract error code has its own message", () => {
  const codes = [
    "validation_error", "not_found", "rate_limited", "model_unavailable", "llm_auth_error",
    "llm_output_error", "llm_truncated", "llm_content_filtered", "sql_rejected", "query_timeout",
    "query_error", "question_timeout",
  ]; // prettier-ignore
  const titles = codes.map((c) => explainError(c).title);
  expect(new Set(titles).size).toBe(codes.length);
  expect(titles).not.toContain(explainError("something_new").title);
});

test("shows withheld explanations, truncation, masking and nulls", async () => {
  const result = {
    ...answer.result,
    rows: [["[pii:email]", null]],
    row_count: 1000,
    truncated: true,
    masked_columns: ["email"],
  };
  reply = () =>
    stream(complete({ ...answer, explanation: null, explanation_flagged: true, chart_spec: null, result }));
  await ask();
  expect(await screen.findByText(/explanation was withheld/)).toBeVisible();
  expect(screen.getByText(/Only the first 1,000 rows/)).toBeVisible();
  expect(screen.getByText("Personal data is masked in: email.")).toBeVisible();
  expect(screen.getByText("empty")).toBeVisible();
  expect(screen.queryByRole("img")).toBeNull();
});

test("stored chats show question, explanation and SQL without rows, and can ask again", async () => {
  sessions = [session];
  messages = [
    { ...answer, result: undefined, id: "m1", question: "Old question", status: "answered", error: null },
    { id: "m2", question: "Bad one", status: "failed", sql: null, explanation: null,
      explanation_flagged: false, chart_spec: null, model: null,
      error: { code: "query_timeout", message: "Too slow." } },
  ];
  render(<AskTab datasetId={DATASET} />);
  await userEvent.click(await screen.findByRole("button", { name: /^Chat, / }));
  expect(await screen.findByText("Old question")).toBeVisible();
  expect(screen.getByText(/Rows are not kept/)).toBeVisible();
  expect(screen.getByText("The query took too long")).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
  await userEvent.click(screen.getAllByRole("button", { name: "Ask again" })[0]);
  expect(await screen.findByRole("table")).toBeVisible();
  expect(JSON.parse(posts("/messages")[0][1].body)).toEqual({ question: "Old question" });
});

test("deletes a chat only after confirmation", async () => {
  sessions = [session];
  render(<AskTab datasetId={DATASET} />);
  await userEvent.click(await screen.findByRole("button", { name: /^Delete Chat/ }));
  expect(sessions).toHaveLength(1);
  await userEvent.click(screen.getByRole("button", { name: "Yes, delete chat" }));
  await vi.waitFor(() => expect(screen.queryByRole("button", { name: /^Chat, / })).toBeNull());
});

test("markup in answers is shown as text", async () => {
  const html = "<img src=x onerror=alert(1)>";
  reply = () =>
    stream(complete({ ...answer, explanation: html, sql: html, model: html,
      result: { ...answer.result, columns: [{ name: html, type: "X" }], rows: [[html]] }, chart_spec: null }));
  await ask(html);
  expect((await screen.findAllByText(html)).length).toBeGreaterThanOrEqual(5);
  expect(document.querySelector("img")).toBeNull();
});
