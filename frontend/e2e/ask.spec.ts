import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const orders = path.join(__dirname, "..", "..", "data", "samples", "orders.csv");
const API = "http://127.0.0.1:8000/api/datasets";

async function ask(page: Page, question: string) {
  await page.getByLabel("Your question").fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
}

test.beforeEach(async ({ page, request }) => {
  const { datasets } = await (await request.get(API)).json();
  for (const { id } of datasets) await request.delete(`${API}/${id}`);
  await page.goto("/");
  await expect(page.getByText("No datasets yet.")).toBeVisible();
});

test("upload, ask, see chart, table and SQL, follow up, reopen, delete", async ({ page }) => {
  await page.getByLabel("Dataset file").setInputFiles(orders);
  await page.getByRole("tab", { name: "Ask" }).click();
  await expect(page.getByText("are sent to the configured model provider")).toBeVisible();
  await expect(page.getByText("The rows in your data are not sent.")).toBeVisible();

  await ask(page, "How many orders per region?");
  await expect(page.getByText("Counts the orders in each region.")).toBeVisible();
  await expect(page.getByRole("img", { name: /Bar chart of orders by region/ })).toBeVisible();
  await expect(page.locator(".bars .point")).toHaveCount(4);
  await expect(page.getByRole("cell", { name: "North", exact: true })).toBeVisible();
  await page.getByText("View SQL").click();
  await expect(page.getByText(/GROUP BY region/)).toBeVisible();

  await ask(page, "And units per month?");
  await expect(page.getByRole("img", { name: /Line chart of units by month/ })).toBeVisible();
  await expect(page.locator(".scatterlayer .point")).toHaveCount(12);

  // Answers survive a look at another tab.
  await page.getByRole("tab", { name: "Schema" }).click();
  await page.getByRole("tab", { name: "Ask" }).click();
  await expect(page.getByText("Counts the orders in each region.")).toBeVisible();

  await page.getByRole("button", { name: "New chat" }).click();
  await page.getByRole("button", { name: /^Chat, / }).click();
  await expect(page.getByText("Rows are not kept in saved chats")).toHaveCount(2);
  await page.getByRole("button", { name: "Ask again" }).first().click();
  await expect(page.locator(".bars .point")).toHaveCount(4);

  await page.getByRole("button", { name: /^Delete Chat, / }).click();
  await page.getByRole("button", { name: "Yes, delete chat" }).click();
  await expect(page.getByRole("button", { name: /^Chat, / })).toHaveCount(0);
});

test("stop, provider outage, unusable answer, withheld text and masked data", async ({ page }) => {
  await page.getByLabel("Dataset file").setInputFiles(orders);
  await page.getByRole("tab", { name: "Ask" }).click();

  await ask(page, "A slow question");
  await expect(page.getByText("Writing a query for your question…")).toBeVisible();
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByText("Stopped.")).toBeVisible();

  await ask(page, "Simulate an outage");
  await expect(page.getByText("No language model is available", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
  await ask(page, "Some nonsense");
  await expect(page.getByText("The model did not give a usable answer")).toBeVisible();
  await ask(page, "An invented number");
  await expect(page.getByText("The explanation was withheld")).toBeVisible();
  await expect(page.locator("body")).not.toContainText("987654");
  await ask(page, "List customer email");
  await expect(page.getByText("Personal data is masked in: customer_email.")).toBeVisible();
  await expect(page.locator("body")).not.toContainText("@example.com");
});

test("G34: markup in names and values stays text inside charts", async ({ page }) => {
  const link = '<a href="https://evil.test/x">click</a>';
  const image = "<img src=x onerror=window.pwned=1>";
  const requests: string[] = [];
  page.on("request", (r) => requests.push(r.url()));
  const csv = `"${link.replaceAll('"', '""')}",n\n${image},1\n"<b>bold</b> &amp; %{x}",2\n"${link.replaceAll('"', '""')}",3\n`;
  await page.getByLabel("Dataset file").setInputFiles({
    name: "hostile.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(csv),
  });
  await page.getByRole("tab", { name: "Ask" }).click();
  await ask(page, "hostile totals");
  const chart = page.getByRole("img", { name: /Bar chart/ });
  await expect(chart.locator(".bars .point")).toHaveCount(3);
  await expect(chart).toContainText("<b>bold</b> &amp; %{x}");
  await expect(chart).toContainText("<b>total</b>");
  await chart.locator(".bars .point path").first().hover({ force: true });
  await expect(chart.locator(".hoverlayer")).toContainText("<");
  expect(await page.locator("figure a, figure img").count()).toBe(0);
  expect(await page.evaluate(() => "pwned" in window)).toBe(false);
  expect(requests.filter((u) => u.includes("evil.test"))).toEqual([]);
});

test("the Ask tab fits a phone screen", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByLabel("Dataset file").setInputFiles(orders);
  await page.getByRole("tab", { name: "Ask" }).click();
  await ask(page, "How many orders per region?");
  await expect(page.locator(".bars .point")).toHaveCount(4);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
});
