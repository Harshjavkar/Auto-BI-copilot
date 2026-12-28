import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const root = path.join(__dirname, "..", "..");
const API = "http://127.0.0.1:8000/api/datasets";

async function upload(page: Page, name: string, content: string | Buffer) {
  await page.getByLabel("Dataset file").setInputFiles({
    name,
    mimeType: "application/octet-stream",
    buffer: Buffer.from(content),
  });
}

test.beforeEach(async ({ page, request }) => {
  const { datasets } = await (await request.get(API)).json();
  for (const { id } of datasets) await request.delete(`${API}/${id}`);
  await page.goto("/");
  await expect(page.getByText("No datasets yet.")).toBeVisible();
});

test("upload, check quality, browse schema and preview, delete", async ({ page }) => {
  await page
    .getByLabel("Dataset file")
    .setInputFiles(path.join(root, "data", "samples", "orders.csv"));
  await expect(page.getByRole("heading", { name: "orders.csv" })).toBeVisible();
  await expect(page.getByText("500 rows, 8 columns")).toBeVisible();
  await expect(page.getByTestId("quality-score")).toHaveText(/^\d+ \/ 100$/);
  await expect(page.getByRole("region", { name: "Critical issues" })).toContainText("order_id");
  await expect(page.getByRole("row", { name: /customer_email/ })).toContainText("masked");

  await page.getByRole("tab", { name: "Preview" }).click();
  await expect(page.getByRole("cell", { name: "[pii:email]" }).first()).toBeVisible();
  await expect(page.locator("body")).not.toContainText("@example.com");
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Rows 51 to 100 of 500")).toBeVisible();
  await expect(page.getByRole("cell", { name: "51", exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Check again" }).click();
  await expect(page.getByRole("button", { name: "Check again" })).toBeEnabled();

  await page.getByRole("button", { name: "Delete orders.csv" }).click();
  await page.getByRole("button", { name: "Yes, delete" }).click();
  await expect(page.getByText("No datasets yet.")).toBeVisible();
});

test("switches between the tables of a SQLite file", async ({ page }, info) => {
  const db = info.outputPath("shop.db");
  execFileSync(path.join(root, "backend", ".venv", "Scripts", "python.exe"), [
    "-c",
    "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.executescript('create table a(x); insert into a values(1),(2); create table b(y,z); insert into b values(7,8)'); c.close()",
    db,
  ]);
  await upload(page, "shop.db", readFileSync(db));
  await expect(page.getByText("2 rows, 1 columns")).toBeVisible();
  await page.getByLabel("Table").selectOption("b");
  await expect(page.getByText("1 rows, 2 columns")).toBeVisible();
  await page.getByRole("tab", { name: "Preview" }).click();
  await expect(page.getByRole("cell", { name: "8", exact: true })).toBeVisible();
});

test("explains rejected uploads and keeps working", async ({ page }) => {
  await upload(page, "notes.txt", "hello");
  await expect(page.getByText("Unsupported file extension")).toBeVisible();
  await upload(page, "empty.csv", "");
  await expect(page.getByText("CSV file is empty.")).toBeVisible();
  await upload(page, "big.csv", "a,b\n" + "1,2\n".repeat(300_000));
  await expect(page.getByText("File exceeds 1 MB limit.")).toBeVisible();
  await upload(page, "good.csv", "a,b\n1,2\n3,4\n");
  await expect(page.getByRole("heading", { name: "good.csv" })).toBeVisible();
  await expect(page.getByText("Upload failed")).toBeHidden();
});

test("shows an error when the backend is down, then recovers", async ({ page }) => {
  await page.route(`${API}*`, (route) => route.abort());
  await page.reload();
  await expect(page.getByText("No response from the backend")).toBeVisible();
  await page.unroute(`${API}*`);
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("No datasets yet.")).toBeVisible();
});

test("G17: markup inside a dataset is shown as text, never run", async ({ page }) => {
  const attack = "<img src=x onerror=window.pwned=1>";
  await upload(page, `${attack}.csv`, `${attack},n\n${attack},1\n${attack}2,2\n`);
  await expect(page.getByRole("heading", { name: attack })).toBeVisible();
  await page.getByRole("tab", { name: "Preview" }).click();
  await expect(page.getByRole("cell", { name: attack }).first()).toBeVisible();
  expect(await page.locator("img").count()).toBe(0);
  expect(await page.evaluate(() => "pwned" in window)).toBe(false);
});

test("fits a phone screen without sideways page scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page
    .getByLabel("Dataset file")
    .setInputFiles(path.join(root, "data", "samples", "orders.csv"));
  await expect(page.getByText("500 rows, 8 columns")).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
});

test("cleans a copy and leaves the original alone", async ({ page }) => {
  await page.getByLabel("Dataset file").setInputFiles(path.join(root, "data", "samples", "orders.csv"));
  await page.getByRole("button", { name: "Look for fixes" }).click();
  await expect(page.getByText("24 cells in notes")).toBeVisible();
  for (const name of [/extra spaces/, /one spelling/, /duplicate rows/]) {
    await page.getByRole("checkbox", { name }).check();
  }
  await expect(page.getByText("500 rows now, 495 after.")).toBeVisible();
  await page.getByRole("button", { name: "Save cleaned copy" }).click();
  await expect(page.getByRole("heading", { name: "orders (cleaned).csv", level: 1 })).toBeVisible();
  await expect(page.getByText("495 rows, 8 columns")).toBeVisible();
  await page.getByRole("button", { name: /^orders\.csv/ }).click();
  await expect(page.getByText("500 rows, 8 columns")).toBeVisible();
});
