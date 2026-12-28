import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8000/api/datasets";

/** 24 months of rising sales, one shop far ahead, one absurd value. */
function planted(): Buffer {
  const lines = ["sold_on,shop,sales"];
  for (let i = 0; i < 240; i++) {
    const month = Math.floor(i / 10);
    const day = `${2024 + Math.floor(month / 12)}-${String((month % 12) + 1).padStart(2, "0")}-${String((i % 10) + 1).padStart(2, "0")}`;
    lines.push(`${day},${i % 5 < 3 ? "Alpha" : `B${i % 5}`},${i === 77 ? 9000 : 100 + month * 5 + (i % 7)}`);
  }
  return Buffer.from(lines.join("\n"));
}

test.beforeEach(async ({ page, request }) => {
  const { datasets } = await (await request.get(API)).json();
  for (const { id } of datasets) await request.delete(`${API}/${id}`);
  await page.goto("/");
  await expect(page.getByText("No datasets yet.")).toBeVisible();
  await page.getByLabel("Dataset file").setInputFiles({
    name: "orders.csv",
    mimeType: "text/csv",
    buffer: planted(),
  });
});

test("insights and an answer go into a report that exports to PDF and Markdown", async ({ page }) => {
  await page.getByRole("tab", { name: "Insights" }).click();
  await expect(page.getByRole("heading", { name: /sales has 1 unusual value/ })).toBeVisible();
  await expect(page.getByRole("img", { name: /chart/ }).first()).toBeVisible();
  await page.getByRole("button", { name: "Reword with the language model" }).click();
  await expect(page.getByText("Reworded finding.").first()).toBeVisible();
  await expect(page.getByText(/failed the checks/)).toBeVisible();
  await expect(page.locator("body")).not.toContainText("987654");
  await page.getByRole("button", { name: /^Add to report: .*unusual/ }).click();
  await expect(page.getByText("Added. See the Report tab.")).toBeVisible();

  await page.getByRole("tab", { name: "Ask" }).click();
  await page.getByLabel("Your question").fill("shops please");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await page.getByRole("button", { name: "Add to report: shops please" }).click();
  await expect(page.getByText("Added. See the Report tab.")).toBeVisible();

  await page.getByRole("tab", { name: "Report" }).click();
  const headings = page.getByRole("list", { name: "Report items" }).getByRole("heading");
  await expect(headings).toHaveText([/unusual/, "shops please"]);
  await page.getByRole("button", { name: "Move up: shops please" }).click();
  await expect(headings).toHaveText(["shops please", /unusual/]);
  await page.getByLabel("Report title").fill("Shop review");
  await page.getByLabel("Note").first().fill("Ask kim@corp.test about Alpha");

  const pdf = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download PDF" }).click();
  const file = await pdf;
  expect(file.suggestedFilename()).toBe("report.pdf");
  expect(readFileSync(await file.path()).subarray(0, 5).toString()).toBe("%PDF-");
  await expect(page.getByLabel("Note").first()).toHaveValue(/Ask \[pii:email\] about Alpha/);

  const markdown = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download Markdown" }).click();
  const text = readFileSync(await (await markdown).path(), "utf8");
  expect(text).toContain("# Shop review");
  expect(text).toContain("| Alpha | 144 |");
  expect(text).not.toContain("corp.test");
});

test("the Insights and Report tabs fit a phone screen", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole("tab", { name: "Insights" }).click();
  await page.getByRole("button", { name: /^Add to report: Most of sales comes/ }).click();
  await expect(page.getByText("Added. See the Report tab.")).toBeVisible();
  for (const tab of ["Insights", "Report"]) {
    await page.getByRole("tab", { name: tab }).click();
    await expect(page.getByRole("img", { name: /chart/ }).first()).toBeVisible();
    if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, `${tab}.png`), fullPage: true });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
  }
});
