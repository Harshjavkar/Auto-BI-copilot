import type { Data, Layout } from "plotly.js-dist-min";
import type { Cell, ChartSpec, QueryResult } from "./chat";

const MAX_BARS = 40;
const MAX_LABEL = 24;
// Validated categorical order for a white background; never cycled (at most 8 series).
const COLORS = [
  "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647",
]; // prettier-ignore
const DATE = /^\d{4}-\d{2}(-\d{2}([T ]\d{2}:\d{2}.*)?)?$/;

/** Plotly renders some HTML tags in labels, so every name and value is escaped first (G34). */
export function escapeLabel(value: Cell | undefined): string {
  if (value === null || value === undefined || value === "") return "(empty)";
  return String(value)
    .replace(/[\u0000-\u001f]+/g, " ")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function shortLabel(value: Cell): string {
  const text = String(value ?? "");
  return escapeLabel(text.length > MAX_LABEL ? `${text.slice(0, MAX_LABEL - 1)}…` : value);
}

export function formatNumber(value: number): string {
  return value.toLocaleString("en-US", { maximumFractionDigits: 6, useGrouping: false });
}

const number = (value: Cell) => (typeof value === "number" ? value : null);

export type Chart = { data: Data[]; layout: Partial<Layout>; note?: string; summary: string };

/** Plotly traces for a chart_spec the backend already checked, or null to show only the table. */
export function buildChart(
  spec: ChartSpec | null | undefined,
  result: Pick<QueryResult, "columns" | "rows">,
  narrow = false,
): Chart | null {
  if (!spec || spec.type === "table" || !spec.x || result.rows.length === 0) return null;
  const index = (name?: string) => result.columns.findIndex((c) => c.name === name);
  const xi = index(spec.x);
  const yi = index(spec.y);
  const si = spec.series ? index(spec.series) : -1;
  if (xi < 0 || (spec.type !== "histogram" && yi < 0)) return null;

  const xName = escapeLabel(spec.x);
  const yName = escapeLabel(spec.y);
  const summary =
    spec.type === "histogram"
      ? `Histogram of ${spec.x}`
      : `${spec.type[0].toUpperCase()}${spec.type.slice(1)} chart of ${spec.y} by ${spec.x}`;
  const layout: Partial<Layout> = {
    autosize: true,
    height: 340,
    margin: { l: 56, r: 16, t: 16, b: 48 },
    paper_bgcolor: "#ffffff",
    plot_bgcolor: "#ffffff",
    font: { family: "inherit", size: 12, color: "#666666" },
    colorway: COLORS,
    showlegend: si >= 0,
    legend: { orientation: "h", y: -0.25 },
    hoverlabel: { align: "left" },
    bargap: 0.3,
    xaxis: { title: { text: xName }, gridcolor: "#e7e7e7", automargin: true, fixedrange: true },
    yaxis: { title: { text: yName }, gridcolor: "#e7e7e7", automargin: true, fixedrange: true },
  };
  const hover = (x: Cell, y: Cell, series?: Cell) =>
    [
      `${xName}: ${escapeLabel(x)}`,
      `${yName}: ${typeof y === "number" ? formatNumber(y) : escapeLabel(y)}`,
      ...(si >= 0 ? [`${escapeLabel(spec.series)}: ${escapeLabel(series)}`] : []),
    ].join("<br>");

  if (spec.type === "histogram") {
    const values = result.rows.map((r) => number(r[xi])).filter((v) => v !== null);
    if (values.length === 0) return null;
    layout.yaxis!.title = { text: "Rows" };
    layout.bargap = 0.05;
    return { data: [{ type: "histogram", x: values, hoverinfo: "x+y" } as Data], layout, summary };
  }

  if (spec.type === "pie") {
    return {
      data: [
        {
          type: "pie",
          labels: result.rows.map((r) => escapeLabel(r[xi])),
          values: result.rows.map((r) => number(r[yi]) ?? 0),
          sort: false,
          hovertext: result.rows.map((r) => hover(r[xi], r[yi])),
          hoverinfo: "text",
          textinfo: "percent",
          marker: { line: { color: "#ffffff", width: 2 } },
        } as Data,
      ],
      layout: { ...layout, showlegend: true, margin: { l: 16, r: 16, t: 16, b: 16 } },
      summary,
    };
  }

  // One group of rows per series, in order of first appearance.
  const groups = new Map<string, Cell[][]>();
  for (const row of result.rows) {
    const key = si >= 0 ? String(row[si]) : "";
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }

  if (spec.type === "bar") {
    // Bars sit at positions 0, 1, 2… so names like "2025" or repeated short labels stay apart.
    const labels: Cell[] = [];
    const position = new Map<string, number>();
    const at = (row: Cell[], i: number) => {
      const key = si >= 0 ? JSON.stringify(row[xi]) : String(i);
      if (!position.has(key)) {
        position.set(key, labels.length);
        labels.push(row[xi]);
      }
      return position.get(key)!;
    };
    const placed = result.rows.map((row, i) => ({ row, at: at(row, i) }));
    const shown = Math.min(labels.length, MAX_BARS);
    const longest = Math.max(...labels.map((l) => String(l ?? "").length));
    const flat = shown > 1 && (longest > 12 || (narrow && shown > 4) || shown > 16);
    const data = [...groups].map(([, rows]) => {
      const inGroup = new Set(rows);
      const bars = placed.filter((p) => inGroup.has(p.row) && p.at < shown);
      const positions = bars.map((p) => p.at);
      const values = bars.map((p) => number(p.row[yi]));
      return {
        type: "bar",
        orientation: flat ? "h" : "v",
        x: flat ? values : positions,
        y: flat ? positions : values,
        name: si >= 0 ? shortLabel(rows[0][si]) : "",
        hovertext: bars.map((p) => hover(p.row[xi], p.row[yi], p.row[si])),
        hoverinfo: "text",
        textposition: "none",
        marker: { cornerradius: 4 },
      } as unknown as Data;
    });
    const ticks = {
      tickmode: "array" as const,
      tickvals: labels.slice(0, shown).map((_, i) => i),
      ticktext: labels.slice(0, shown).map(shortLabel),
      showgrid: false,
    };
    const [names, amounts] = [
      { ...layout.xaxis, ...ticks },
      { ...layout.yaxis, zeroline: true, zerolinecolor: "#c2c2c2" },
    ];
    if (flat) {
      layout.xaxis = { ...amounts };
      layout.yaxis = { ...names, autorange: "reversed" };
      layout.height = Math.max(260, 90 + shown * 24 * Math.min(groups.size, 3));
    } else {
      layout.xaxis = names;
      layout.yaxis = amounts;
    }
    const note =
      labels.length > shown
        ? `The chart shows the first ${shown} of ${labels.length}. The table has all of them.`
        : undefined;
    return { data, layout, summary, note };
  }

  // Line and scatter.
  const xs = result.rows.map((r) => r[xi]).filter((v) => v !== null);
  const kind = xs.every((v) => typeof v === "number")
    ? "linear"
    : xs.every((v) => DATE.test(String(v)))
      ? "date"
      : "category";
  const order = (a: Cell, b: Cell) =>
    typeof a === "number" && typeof b === "number" ? a - b : String(a) < String(b) ? -1 : 1;
  layout.xaxis = {
    ...layout.xaxis,
    type: kind,
    ...(kind === "category"
      ? { categoryorder: "array", categoryarray: [...new Set(xs)].sort(order).map(escapeLabel) }
      : {}),
  } as Layout["xaxis"];
  const data = [...groups].map(([, rows]) => {
    const points = rows.filter((r) => r[xi] !== null);
    if (spec.type === "line") points.sort((a, b) => order(a[xi], b[xi]));
    return {
      type: "scatter",
      mode: spec.type === "line" ? (points.length <= 60 ? "lines+markers" : "lines") : "markers",
      x: points.map((r) => (kind === "category" ? escapeLabel(r[xi]) : r[xi])),
      y: points.map((r) => number(r[yi])),
      name: si >= 0 ? shortLabel(rows[0][si]) : "",
      hovertext: points.map((r) => hover(r[xi], r[yi], r[si])),
      hoverinfo: "text",
      line: { width: 2 },
      marker: { size: 8, line: { color: "#ffffff", width: spec.type === "line" ? 0 : 1 } },
    } as Data;
  });
  return { data, layout, summary };
}
