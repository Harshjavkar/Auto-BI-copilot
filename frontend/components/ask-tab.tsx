"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Chart } from "@/components/chart";
import { PinButton } from "@/components/pin-button";
import { ResultTable } from "@/components/result-table";
import { ErrorState, LoadingState } from "@/components/states";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import {
  askQuestion,
  explainError,
  progressText,
  type Answer,
  type ChatMessage,
  type ChatSession,
  type ChatSessionDetail,
  type ChatSessionList,
} from "@/lib/chat";
import { formatCount } from "@/lib/format";
import { useApi } from "@/lib/use-api";
import { cn } from "@/lib/utils";

const MAX_QUESTION = 1000;

/** Which chat is on screen. `key` stays the same when a new chat gets its session id. */
type Open = { key: number; sessionId: string | null; stored: boolean };

export function AskTab({ datasetId, onPinned }: { datasetId: string; onPinned?: () => void }) {
  const sessions = useApi<ChatSessionList>(`/api/datasets/${datasetId}/chat/sessions`);
  const [open, setOpen] = useState<Open>({ key: 0, sessionId: null, stored: false });
  const [confirming, setConfirming] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const newChat = () => setOpen((o) => ({ key: o.key + 1, sessionId: null, stored: false }));

  async function remove(id: string) {
    setConfirming(null);
    setDeleteError(null);
    try {
      await api(`/api/chat/sessions/${id}`, { method: "DELETE" });
      if (open.sessionId === id) newChat();
      sessions.reload();
    } catch (cause) {
      setDeleteError((cause as Error).message);
    }
  }

  const list = sessions.data?.sessions ?? [];
  return (
    <div className="grid gap-6 pt-2 xl:grid-cols-[minmax(0,1fr)_13rem]">
      <div className="min-w-0">
        {open.sessionId && open.stored ? (
          <StoredChat key={open.key} sessionId={open.sessionId} onPinned={onPinned} />
        ) : (
          <Conversation
            key={open.key}
            datasetId={datasetId}
            history={[]}
            onPinned={onPinned}
            sessionId={open.sessionId}
            onCreated={(id) => {
              setOpen((o) => ({ ...o, sessionId: id }));
              sessions.reload();
            }}
          />
        )}
      </div>
      <section aria-label="Chats" className="space-y-2 xl:order-last">
        <Button variant="outline" size="sm" className="w-full" onClick={newChat}>
          New chat
        </Button>
        {deleteError && <ErrorState title="Delete failed" message={deleteError} />}
        {sessions.error ? (
          <ErrorState
            title="Could not load chats"
            message={sessions.error}
            onRetry={sessions.reload}
          />
        ) : (
          <ul className="space-y-1">
            {list.map((s) => (
              <li
                key={s.id}
                className={cn("rounded-md", s.id === open.sessionId ? "bg-accent" : "")}
              >
                {confirming === s.id ? (
                  <div className="flex flex-wrap items-center gap-1 p-2 text-xs">
                    <span className="w-full">Delete this chat?</span>
                    <Button variant="destructive" size="xs" onClick={() => void remove(s.id)}>
                      Yes, delete chat
                    </Button>
                    <Button variant="outline" size="xs" onClick={() => setConfirming(null)}>
                      Keep
                    </Button>
                  </div>
                ) : (
                  <div className="flex items-center">
                    <button
                      className="hover:bg-accent/50 min-w-0 flex-1 truncate rounded-md px-2 py-1.5 text-left text-sm"
                      aria-current={s.id === open.sessionId}
                      onClick={() =>
                        setOpen((o) =>
                          o.sessionId === s.id
                            ? o
                            : { key: o.key + 1, sessionId: s.id, stored: true },
                        )
                      }
                    >
                      {chatLabel(s)}
                    </button>
                    <Button
                      variant="ghost"
                      size="xs"
                      aria-label={`Delete ${chatLabel(s)}`}
                      onClick={() => setConfirming(s.id)}
                    >
                      Delete
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function chatLabel(session: ChatSession): string {
  const time = new Date(session.created_at).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
  return `Chat, ${time}`;
}

function StoredChat({ sessionId, onPinned }: { sessionId: string; onPinned?: () => void }) {
  const { data, error, reload } = useApi<ChatSessionDetail>(`/api/chat/sessions/${sessionId}`);
  // Keep the first load: later answers are shown live, with their rows.
  if (error && !data) {
    return <ErrorState title="Could not open this chat" message={error} onRetry={reload} />;
  }
  if (!data) return <LoadingState label="Loading chat" />;
  return (
    <Conversation
      datasetId={data.session.dataset_id}
      sessionId={sessionId}
      session={data.session}
      history={data.messages}
      onPinned={onPinned}
    />
  );
}

type Entry = {
  id: number;
  question: string;
  progress: string;
  answer?: Answer;
  error?: { code: string; message: string };
  stopped?: boolean;
};

function Conversation({
  datasetId,
  sessionId,
  session,
  history,
  onCreated,
  onPinned,
}: {
  datasetId: string;
  sessionId: string | null;
  session?: ChatSession;
  history: ChatMessage[];
  onCreated?: (id: string) => void;
  onPinned?: () => void;
}) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [text, setText] = useState("");
  const [samples, setSamples] = useState(session?.privacy_mode === "schema_plus_samples");
  const [busy, setBusy] = useState(false);
  const running = useRef<AbortController | null>(null);
  const activeSession = useRef(sessionId);
  const lastId = useRef(0);
  const ids = useId();

  useEffect(() => () => running.current?.abort(), []);

  async function ask(question: string) {
    if (running.current || !question.trim()) return;
    const controller = new AbortController();
    running.current = controller;
    setBusy(true);
    const id = (lastId.current += 1);
    const update = (change: Partial<Entry>) => {
      setEntries((all) => all.map((e) => (e.id === id ? { ...e, ...change } : e)));
    };
    setEntries((all) => [...all, { id, question, progress: progressText({ stage: "received", attempt: 0 }) }]);
    try {
      if (!activeSession.current) {
        const created = await api<ChatSession>(`/api/datasets/${datasetId}/chat/sessions`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ privacy_mode: samples ? "schema_plus_samples" : "schema_only" }),
          signal: controller.signal,
        });
        activeSession.current = created.id;
        onCreated?.(created.id);
      }
      const answer = await askQuestion(
        activeSession.current,
        question,
        (status) => update({ progress: progressText(status) }),
        controller.signal,
      );
      update({ answer });
    } catch (cause) {
      if (controller.signal.aborted) update({ stopped: true });
      else if (cause instanceof ApiError) update({ error: { code: cause.code, message: cause.message } });
      else update({ error: { code: "unknown_error", message: "" } });
    } finally {
      running.current = null;
      setBusy(false);
    }
  }

  function submit() {
    const question = text.trim();
    if (!question || busy) return;
    setText("");
    void ask(question);
  }

  const locked = sessionId !== null || entries.length > 0;
  return (
    <div className="space-y-6">
      {history.length === 0 && entries.length === 0 && (
        <div className="text-muted-foreground space-y-1 text-sm">
          <p className="text-foreground font-medium">Ask a question about this dataset</p>
          <p>For example: “How many rows are there per category?”</p>
        </div>
      )}
      <ol className="space-y-8" aria-label="Questions and answers">
        {history.map((m) => (
          <li key={m.id} className="space-y-3">
            <Question text={m.question} />
            {m.status === "answered" ? (
              <>
                <Explanation text={m.explanation ?? null} flagged={m.explanation_flagged ?? false} />
                <p className="text-muted-foreground text-sm">
                  Rows are not kept in saved chats. Ask again to see the result.
                </p>
              </>
            ) : (
              <Failure code={m.error?.code ?? ""} message={m.error?.message ?? ""} />
            )}
            {m.sql && <Sql sql={m.sql} />}
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" disabled={busy} onClick={() => void ask(m.question)}>
                Ask again
              </Button>
              {m.status === "answered" && (
                <PinButton
                  datasetId={datasetId}
                  pin={{ kind: "answer", message_id: m.id }}
                  about={m.question}
                  onPinned={onPinned}
                />
              )}
            </div>
          </li>
        ))}
        {entries.map((e) => (
          <li key={e.id} className="space-y-3">
            <Question text={e.question} />
            {e.answer ? (
              <>
                <AnswerView answer={e.answer} />
                <div className="flex flex-wrap items-center gap-2">
                  <PinButton
                    datasetId={datasetId}
                    pin={{ kind: "answer", message_id: e.answer.message_id }}
                    about={e.question}
                    onPinned={onPinned}
                  />
                  {e.answer.chart_spec && e.answer.chart_spec.type !== "table" && (
                    <PinButton
                      datasetId={datasetId}
                      pin={{ kind: "chart", message_id: e.answer.message_id }}
                      label="Add chart only"
                      about={e.question}
                      onPinned={onPinned}
                    />
                  )}
                </div>
              </>
            ) : e.error ? (
              <Failure
                code={e.error.code}
                message={e.error.message}
                onRetry={
                  busy
                    ? undefined
                    : () => {
                        setEntries((all) => all.filter((other) => other.id !== e.id));
                        void ask(e.question);
                      }
                }
              />
            ) : e.stopped ? (
              <div className="flex items-center gap-3 text-sm">
                <span>Stopped.</span>
                <Button variant="outline" size="sm" disabled={busy} onClick={() => void ask(e.question)}>
                  Ask again
                </Button>
              </div>
            ) : (
              <p role="status" className="text-muted-foreground animate-pulse text-sm">
                {e.progress}…
              </p>
            )}
          </li>
        ))}
      </ol>

      <form
        className="space-y-2"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <label htmlFor={`${ids}-q`} className="text-sm font-medium">
          Your question
        </label>
        <textarea
          id={`${ids}-q`}
          rows={2}
          maxLength={MAX_QUESTION}
          value={text}
          aria-describedby={`${ids}-privacy`}
          className="bg-background focus-visible:ring-ring/50 focus-visible:border-ring w-full rounded-md border px-3 py-2 text-sm outline-none focus-visible:ring-3"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
        />
        <div className="flex flex-wrap items-center gap-3">
          {/* Two separate buttons, so a double click on Ask cannot press Stop. */}
          <Button type="submit" disabled={busy || !text.trim()}>
            Ask
          </Button>
          {busy && (
            <Button type="button" variant="outline" onClick={() => running.current?.abort()}>
              Stop
            </Button>
          )}
          <span className="text-muted-foreground text-xs tabular-nums">
            {text.length} / {MAX_QUESTION}
          </span>
        </div>
        <label className={cn("flex items-start gap-2 text-xs", locked && "opacity-60")}>
          <input
            type="checkbox"
            className="mt-0.5"
            checked={samples}
            disabled={locked}
            onChange={(e) => setSamples(e.target.checked)}
          />
          Also send a few sample rows, with detected personal data masked. This can be chosen only
          when a chat starts.
        </label>
        <p id={`${ids}-privacy`} className="text-muted-foreground text-xs">
          Your question and the table and column names are sent to the configured model provider.
          {samples
            ? " This chat also sends masked sample rows."
            : " The rows in your data are not sent."}
        </p>
      </form>
    </div>
  );
}

function Question({ text }: { text: string }) {
  return <h3 className="text-base font-medium break-words whitespace-pre-wrap">{text}</h3>;
}

function Explanation({ text, flagged }: { text: string | null; flagged: boolean }) {
  if (flagged) {
    return (
      <p className="text-muted-foreground text-sm">
        The explanation was withheld because it contained a number that is not in the result. The
        table below comes straight from your data.
      </p>
    );
  }
  return text ? <p className="text-sm break-words">{text}</p> : null;
}

function Sql({ sql }: { sql: string }) {
  return (
    <details className="text-sm">
      <summary className="cursor-pointer">View SQL</summary>
      <pre className="bg-muted mt-2 overflow-x-auto rounded-md p-3 text-xs whitespace-pre-wrap">
        {sql}
      </pre>
    </details>
  );
}

function Failure({
  code,
  message,
  onRetry,
}: {
  code: string;
  message: string;
  onRetry?: () => void;
}) {
  const { title, hint, retry } = explainError(code);
  return (
    <Alert variant="destructive">
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>
        <p>{hint}</p>
        {message && <p className="text-xs break-words">Details: {message}</p>}
        {retry && onRetry && (
          <Button variant="outline" size="sm" className="mt-2" onClick={onRetry}>
            Try again
          </Button>
        )}
      </AlertDescription>
    </Alert>
  );
}

function AnswerView({ answer }: { answer: Answer }) {
  const { result } = answer;
  return (
    <div className="space-y-3">
      <Explanation text={answer.explanation} flagged={answer.explanation_flagged} />
      <Chart spec={answer.chart_spec} result={result} />
      <ResultTable columns={result.columns} rows={result.rows} />
      {result.truncated && (
        <p className="text-sm">
          Only the first {formatCount(result.row_count)} rows are shown. More rows match, so totals
          you add up from this table would be too low.
        </p>
      )}
      {result.masked_columns.length > 0 && (
        <p className="text-sm break-words">
          Personal data is masked in: {result.masked_columns.join(", ")}.
        </p>
      )}
      <Sql sql={answer.sql} />
      <p className="text-muted-foreground text-xs break-words">
        Query written by {answer.model}
        {answer.attempts > 1 && ` after ${answer.attempts} attempts`}. Check the SQL before you rely
        on it.
      </p>
    </div>
  );
}
