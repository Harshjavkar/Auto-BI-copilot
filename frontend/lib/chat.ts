import { API_URL, ApiError } from "./api";
import type { components } from "./api-types";

type Schemas = components["schemas"];
export type ChatSession = Schemas["ChatSessionOut"];
export type ChatSessionList = Schemas["ChatSessionList"];
export type ChatSessionDetail = Schemas["ChatSessionDetail"];
export type ChatMessage = Schemas["ChatMessageOut"];

// The stream's event shapes come from docs/contract/phase3.md and phase4.md: OpenAPI does
// not describe them.
export type Cell = string | number | boolean | null;
export type ChartSpec = {
  type: "bar" | "line" | "scatter" | "histogram" | "pie" | "table";
  x?: string;
  y?: string;
  series?: string;
};
export type QueryResult = {
  columns: { name: string; type: string }[];
  rows: Cell[][];
  row_count: number;
  truncated: boolean;
  elapsed_ms: number;
  masked_columns: string[];
};
export type Answer = {
  message_id: string;
  sql: string;
  explanation: string | null;
  explanation_flagged: boolean;
  chart_spec: ChartSpec | null;
  result: QueryResult;
  model: string;
  attempts: number;
};
export type Status = { stage: string; attempt: number; model?: string };
export type StreamEvent =
  | { name: "status"; data: Status }
  | { name: "answer"; data: Answer }
  | { name: "error"; data: { code: string; message: string } }
  | { name: "done"; data: { message_id: string } };

/** Cuts a server-sent event stream into events, whatever the chunk boundaries are. */
export class EventParser {
  private buffer = "";

  push(text: string): StreamEvent[] {
    this.buffer += text;
    const events: StreamEvent[] = [];
    // A "\r" at the very end may be half of "\r\n": the pattern needs the full blank line.
    for (;;) {
      const end = /\r?\n\r?\n/.exec(this.buffer);
      if (!end) return events;
      const block = this.buffer.slice(0, end.index);
      this.buffer = this.buffer.slice(end.index + end[0].length);
      let name = "";
      const data: string[] = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (name && data.length) {
        events.push({ name, data: JSON.parse(data.join("\n")) } as StreamEvent);
      }
    }
  }
}

const interrupted = () =>
  new ApiError(0, "stream_interrupted", "The connection closed before the answer was finished.");

/**
 * Ask one question and resolve with the answer. Progress goes to `onStatus`. Every failure,
 * including a stream that ends early, is thrown as an ApiError. An abort is thrown as is.
 */
export async function askQuestion(
  sessionId: string,
  question: string,
  onStatus: (status: Status) => void,
  signal: AbortSignal,
): Promise<Answer> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}/api/chat/sessions/${sessionId}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
      signal,
    });
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new ApiError(0, "network_error", "No response from the backend.");
  }
  if (!response.ok || !response.body) {
    const body = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      body?.error?.code ?? "unknown_error",
      body?.error?.message ?? "The backend returned an unexpected response.",
    );
  }

  const parser = new EventParser();
  const decoder = new TextDecoder(); // keeps characters that are split across chunks
  const reader = response.body.getReader();
  const stop = () => void reader.cancel().catch(() => {});
  signal.addEventListener("abort", stop);
  let answer: Answer | null = null;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      signal.throwIfAborted();
      if (done) break;
      for (const event of parser.push(decoder.decode(value, { stream: true }))) {
        if (event.name === "status") onStatus(event.data);
        else if (event.name === "answer") answer = event.data;
        else if (event.name === "error") {
          throw new ApiError(200, event.data.code, event.data.message);
        } else if (event.name === "done" && answer) return answer;
      }
    }
  } catch (cause) {
    if (signal.aborted || cause instanceof ApiError) throw cause;
    throw interrupted();
  } finally {
    signal.removeEventListener("abort", stop);
    stop();
  }
  if (answer) return answer; // complete answer, only the closing event is missing
  throw interrupted();
}

export function progressText({ stage, attempt }: Status): string {
  const again = attempt > 1 ? ` (attempt ${attempt})` : "";
  switch (stage) {
    case "generating":
      return `Writing a query for your question${again}`;
    case "validating":
      return `Checking that the query is safe${again}`;
    case "retrying":
      return `That query did not work. Trying again${again}`;
    case "executing":
      return `Running the query on your data${again}`;
    default:
      return "Reading your question";
  }
}

type Explained = { title: string; hint: string; retry: boolean };

const ERRORS: Record<string, Explained> = {
  validation_error: {
    title: "This question cannot be sent",
    hint: "Use 1 to 1000 characters.",
    retry: false,
  },
  not_found: {
    title: "This chat no longer exists",
    hint: "The chat or its dataset was deleted. Start a new chat.",
    retry: false,
  },
  rate_limited: {
    title: "Too many questions in a short time",
    hint: "Wait a minute, then try again.",
    retry: true,
  },
  model_unavailable: {
    title: "No language model is available",
    hint: "Schema, preview and quality checks still work. Try again in a minute.",
    retry: true,
  },
  llm_auth_error: {
    title: "The model provider rejected the API key",
    hint: "Set a valid NVIDIA_API_KEY in backend/.env and restart the backend.",
    retry: false,
  },
  llm_output_error: {
    title: "The model did not give a usable answer",
    hint: "Try again, or ask in a simpler way.",
    retry: true,
  },
  llm_truncated: {
    title: "The model's answer was cut off",
    hint: "Try again, or ask for less at once.",
    retry: true,
  },
  llm_content_filtered: {
    title: "The model provider blocked this answer",
    hint: "Ask in different words.",
    retry: false,
  },
  sql_rejected: {
    title: "The query was blocked by the safety check",
    hint: "Only questions that read this dataset can run. Try again or rephrase.",
    retry: true,
  },
  query_timeout: {
    title: "The query took too long",
    hint: "Ask for a smaller part of the data, for example one region or one month.",
    retry: true,
  },
  query_error: {
    title: "The query could not run on this data",
    hint: "Try again, or name the columns you mean.",
    retry: true,
  },
  question_timeout: {
    title: "This question took too long",
    hint: "Try again, or ask something simpler.",
    retry: true,
  },
  network_error: {
    title: "The backend did not respond",
    hint: "Check that it is running, then try again.",
    retry: true,
  },
  stream_interrupted: {
    title: "The connection was lost",
    hint: "The answer did not arrive. Try again.",
    retry: true,
  },
};

export function explainError(code: string): Explained {
  return (
    ERRORS[code] ?? {
      title: "Something went wrong",
      hint: "Try again. If it keeps failing, check the backend window.",
      retry: true,
    }
  );
}
