import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

// Both modes from one library, in English and Arabic (RTL), against deterministic fake models (backend/tests/e2e_server.py).
const KEY = () => readFileSync(resolve(import.meta.dirname, "../../data/e2e/e2e-key.txt"), "utf-8").trim();
const REGULATION = resolve(import.meta.dirname, "../../backend/demo/model-workplace-regulation.pdf");

async function open(page: Page, route: string, lang = "en") {
  // The "#key=" link stores the key on first load only; afterwards the app is navigated with plain "#/" routes.
  const fresh = !page.url().startsWith("http");
  await page.goto(fresh ? `/?lang=${lang}#key=${KEY()}&${route}` : `/?lang=${lang}#/${route.replace(/^\//, "")}`);
}

async function bookId(page: Page, filename: string): Promise<string> {
  const r = await page.request.get("/v1/documents", { headers: { Authorization: `Bearer ${KEY()}` } });
  return (await r.json()).documents.find((d: { filename: string }) => d.filename === filename).id;
}

async function axe(page: Page) {
  const res = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  const bad = res.violations.filter((v) => v.impact === "critical" || v.impact === "serious");
  if (process.env.AXE_DEBUG) for (const v of bad) for (const n of v.nodes) console.log(`AXE ${v.id} ${n.target.join(" ")} | ${n.html.slice(0, 120)} | ${n.failureSummary?.replace(/\s+/g, " ").slice(0, 220)}`);
  expect(bad.map((v) => `${v.id}: ${v.nodes.length} × ${v.nodes[0]?.target.join(" ")}`)).toEqual([]);
}

test("library → book home → interactive book for children (Recording 1)", async ({ page }) => {
  await open(page, "/");
  await expect(page.locator(".cover")).toHaveCount(2);  // both documents, one library
  await axe(page);
  await open(page, `books/${await bookId(page, "science-and-life-part-1.pdf")}`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Science and Life");
  await expect(page.locator(".outputs-menu .output-tile")).toHaveCount(6);
  await axe(page);
  await page.getByRole("link", { name: "Open for kids" }).click();
  await expect(page.locator(".spread img").first()).toBeVisible();
  await page.locator(".overlay").first().click();
  await expect(page.locator(".modal")).toBeVisible();
  await axe(page);
  await page.keyboard.press("Escape");
});

test("Arabic switches the whole app to right-to-left", async ({ page }) => {
  await open(page, "/", "ar");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.locator("html")).toHaveAttribute("lang", "ar");
  await expect(page.getByRole("link", { name: "محرك جريدز للتعلّم" })).toBeVisible();
  const id = await bookId(page, "science-and-life-part-1.pdf");
  await open(page, `books/${id}`, "ar");
  await expect(page.getByText("ما في الكتاب").or(page.locator(".outputs-menu"))).toBeVisible();
  await axe(page);
});

test("practice: a round, an answer, feedback and mastery", async ({ page }) => {
  const id = await bookId(page, "science-and-life-part-1.pdf");
  await open(page, `books/${id}/practice`);
  await page.getByRole("button", { name: /Start a round/ }).click();
  await page.locator(".practice-q .options .tile").first().click();
  await expect(page.locator(".feedback")).toBeVisible();
  await axe(page);
});

test("Matn: flip-book with inserted pages, article index and a working explainer (Recording 3)", async ({ page }) => {
  const id = await bookId(page, "model-workplace-regulation.pdf");
  await open(page, `books/${id}/flip`);
  await expect(page.locator(".leaf-cover")).toBeVisible();
  await page.getByRole("button", { name: /Index/ }).click();
  await expect(page.locator(".flip-index")).toContainText("Article 5");
  await page.locator(".flip-index button", { hasText: "Article 5" }).click();
  await expect(page.locator(".flip-bar")).toContainText("page 3 of 6");
  for (let n = 0; n < 12 && !(await page.locator(".leaf-explainer").isVisible()); n++) await page.getByRole("button", { name: "Next page" }).click();
  const ex = page.locator(".leaf-explainer .explainer");
  await expect(ex).toBeVisible();
  const before = await ex.locator(".ex-result").textContent();
  await ex.locator('input[type="number"]').first().fill("7");
  await expect(ex.locator(".ex-result")).not.toHaveText(before ?? "");
  await expect(ex.locator(".cite")).toContainText("Article");
  await axe(page);
});

test("teacher review: approving an item updates the queue", async ({ page }) => {
  const id = await bookId(page, "science-and-life-part-1.pdf");
  await open(page, `books/${id}/review`);
  const tab = page.getByRole("tab", { name: /To review/ });
  await expect(tab).toContainText("(");  // counts loaded
  const count = Number((await tab.textContent())?.match(/\((\d+)\)/)?.[1]);
  await page.locator(".review-item").first().getByRole("button", { name: /Approve/ }).click();
  await expect(tab).toContainText(`(${count - 1})`);
  await axe(page);
});

test("upload: the estimate and the choices come before anything starts", async ({ page }) => {
  await open(page, "/");
  await page.locator('input[type="file"]').setInputFiles(REGULATION);
  await expect(page.locator(".upload-dialog")).toContainText("6 pages");
  await expect(page.locator(".estimate-list li")).toHaveCount(6);
  await page.getByRole("button", { name: "General readers" }).click();
  await expect(page.locator(".estimate-total")).toContainText("no price set");  // local models: no invented price
  await axe(page);
  await page.getByRole("button", { name: "Start" }).click();
  await expect(page).toHaveURL(/#\/books\/[\w-]+/);  // the same file again: opens the existing book
});
