import { expect, test } from "vitest";
import { buildChart, escapeLabel } from "@/lib/chart";
import type { Cell, ChartSpec } from "@/lib/chat";

const build = (spec: ChartSpec, rows: Cell[][], names = ["a", "b", "s"], narrow = false) =>
  buildChart(spec, { columns: names.map((name) => ({ name, type: "X" })), rows }, narrow);
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const trace = (chart: ReturnType<typeof build>, i = 0) => chart!.data[i] as any;

test("no chart for a missing spec, a table spec, no rows or an unknown column", () => {
  const rows: Cell[][] = [["x", 1]];
  expect(buildChart(null, { columns: [], rows })).toBeNull();
  expect(build({ type: "table" }, rows)).toBeNull();
  expect(build({ type: "bar", x: "a", y: "b" }, [])).toBeNull();
  expect(build({ type: "bar", x: "nope", y: "b" }, rows)).toBeNull();
});

test("hostile names and values are escaped everywhere (G34)", () => {
  const evil = '<a href="https://evil.test">x</a>';
  for (const type of ["bar", "line", "scatter", "pie", "histogram"] as const) {
    const chart = build({ type, x: evil, y: "<b>y</b>", series: "<i>s</i>" }, [[evil, 1, evil], [evil, 2, "z"]],
      [evil, "<b>y</b>", "<i>s</i>"]);
    if (type === "histogram") continue; // text x: nothing to draw
    const text = JSON.stringify([chart!.data, chart!.layout]).replaceAll("<br>", "");
    expect(text).not.toMatch(/[<>]/);
  }
  const numbers = build({ type: "histogram", x: evil }, [[1], [2]], [evil]);
  expect(JSON.stringify([numbers!.data, numbers!.layout])).not.toMatch(/[<>]/);
  expect(escapeLabel("&lt;b&gt;")).toBe("&amp;lt;b&amp;gt;");
});

test("nulls: an empty label on bars, a gap in the values, dropped from a line's axis", () => {
  const bar = build({ type: "bar", x: "a", y: "b" }, [[null, 1], ["x", null]]);
  expect(bar!.layout.xaxis!.ticktext).toEqual(["(empty)", "x"]);
  expect(trace(bar).y).toEqual([1, null]);
  const line = build({ type: "line", x: "a", y: "b" }, [[null, 1], ["2025-02", 2], ["2025-01", null]]);
  expect(trace(line).x).toEqual(["2025-01", "2025-02"]);
  expect(trace(line).y).toEqual([null, 2]);
});

test("one row draws one bar", () => {
  expect(trace(build({ type: "bar", x: "a", y: "b" }, [["x", 5]])).y).toEqual([5]);
});

test("many categories are cut with a note; long labels are shortened but stay separate", () => {
  const rows = Array.from({ length: 60 }, (_, i): Cell[] => [`${"long name ".repeat(5)}${i}`, i]);
  const chart = build({ type: "bar", x: "a", y: "b" }, rows)!;
  expect(chart.note).toContain("first 40 of 60");
  expect(trace(chart).orientation).toBe("h");
  expect(new Set(trace(chart).y).size).toBe(40);
  const ticks = chart.layout.yaxis!.ticktext as string[];
  expect(ticks.every((t) => t.length <= 24)).toBe(true);
  expect(trace(chart).hovertext[7]).toContain("long name 7");
});

test("a phone gets horizontal bars", () => {
  const rows: Cell[][] = ["a", "b", "c", "d", "e"].map((v) => [v, 1]);
  expect(trace(build({ type: "bar", x: "a", y: "b" }, rows)).orientation).toBe("v");
  expect(trace(build({ type: "bar", x: "a", y: "b" }, rows, undefined, true)).orientation).toBe("h");
});

test("series become separate traces that share positions", () => {
  const rows: Cell[][] = [["x", 1, "p"], ["x", 2, "q"], ["y", 3, "q"]];
  const chart = build({ type: "bar", x: "a", y: "b", series: "s" }, rows)!;
  expect(chart.data).toHaveLength(2);
  expect(trace(chart, 1).x).toEqual([0, 1]);
  expect(chart.layout.showlegend).toBe(true);
});

test("quarters use a sorted category axis, numbers a linear one", () => {
  const line: ChartSpec = { type: "line", x: "a", y: "b" };
  const quarters = build(line, [["2025-Q2", 1], ["2025-Q1", 2]])!;
  expect(quarters.layout.xaxis!.type).toBe("category");
  expect(trace(quarters).x).toEqual(["2025-Q1", "2025-Q2"]);
  expect(build(line, [[10, 1], [9, 2]])!.layout.xaxis!.type).toBe("linear");
  expect(trace(build(line, [[10, 1], [9, 2]])).x).toEqual([9, 10]);
});
