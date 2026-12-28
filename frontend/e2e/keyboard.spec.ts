import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const orders = path.join(__dirname, "..", "..", "data", "samples", "orders.csv");
const API = "http://127.0.0.1:8000/api/datasets";

/** Controls a screen reader would announce without a name. */
const unnamed = (page: Page) =>
  page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>("button, input, select, textarea, a, summary, [role=tab]")]
      .filter((e) => e.offsetParent !== null)
      .filter((e) => {
        const labels = [...((e as HTMLInputElement).labels ?? [])].map((l) => l.textContent).join("");
        return !(e.getAttribute("aria-label") || labels || e.textContent || "").trim();
      })
      .map((e) => e.outerHTML.slice(0, 200)),
  );

/** Press Tab until `name` has the focus. Fails when the keyboard cannot reach it. */
async function tabTo(page: Page, role: "button" | "tab" | "textbox", name: string | RegExp) {
  const target = page.getByRole(role, { name }).first();
  for (let i = 0; i < 80; i++) {
    if (await target.evaluate((e) => e === document.activeElement)) return target;
    await page.keyboard.press("Tab");
  }
  throw new Error(`Tab never reached ${name}`);
}

test("the whole flow works with the keyboard, and every control has a name", async ({ page, request }) => {
  const { datasets } = await (await request.get(API)).json();
  for (const { id } of datasets) await request.delete(`${API}/${id}`);
  await page.goto("/");
  await expect(page.getByText("No datasets yet.")).toBeVisible();
  expect(await unnamed(page)).toEqual([]);

  const chooser = page.waitForEvent("filechooser");
  await tabTo(page, "button", "Upload dataset");
  await page.keyboard.press("Enter");
  await (await chooser).setFiles(orders);

  await expect(page.getByRole("tab", { name: "Schema" })).toBeVisible();
  await tabTo(page, "tab", "Schema");
  for (const name of ["Preview", "Ask"]) {
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("tab", { name })).toHaveAttribute("aria-selected", "true");
    expect(await unnamed(page)).toEqual([]);
  }
  await tabTo(page, "textbox", "Your question");
  await page.keyboard.type("How many orders per region?");
  await page.keyboard.press("Enter");
  await expect(page.getByText("Counts the orders in each region.")).toBeVisible();
  expect(await unnamed(page)).toEqual([]);

  await page.getByRole("tab", { name: "Ask" }).focus();
  await tabTo(page, "button", /^Add to report/);
  await page.keyboard.press("Enter");
  await expect(page.getByText("Added. See the Report tab.")).toBeVisible();

  for (const name of ["Insights", "Report"]) {
    await page.getByRole("tab", { name: "Ask" }).focus();
    await page.keyboard.press("ArrowRight");
    if (name === "Report") await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("tabpanel", { name }).getByRole("button").first()).toBeVisible();
    expect(await unnamed(page)).toEqual([]);
  }
  const download = page.waitForEvent("download");
  await tabTo(page, "button", "Download Markdown");
  await page.keyboard.press("Enter");
  await download;

  // The focus must be visible.
  const outline = await page.evaluate(() => {
    const s = getComputedStyle(document.activeElement!);
    return s.outlineStyle !== "none" || s.boxShadow !== "none";
  });
  expect(outline).toBe(true);
});
