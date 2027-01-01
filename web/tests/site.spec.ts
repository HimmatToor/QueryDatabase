// Phase 7 acceptance: the built site, served statically with no API, is fully usable,
// works at phone width and is keyboard accessible. Runs on the desktop and phone projects.
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const PAGES = [
  { path: "/", heading: "Index advice" },
  { path: "/playground", heading: "Follow one query from plan to proof" },
  { path: "/workloads", heading: "Every index costs something" },
  { path: "/results", heading: "One test run, reported as it came out" },
  { path: "/how-it-works", heading: "Models propose. Postgres decides." },
];

async function open(page: Page, path: string) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  // Any request to an API would mean the site depends on one; there must be none.
  const apiCalls: string[] = [];
  page.on("request", (r) => {
    const url = new URL(r.url());
    if (url.host !== "127.0.0.1:4173") apiCalls.push(r.url());
  });
  await page.goto(`/#${path}`);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  return { errors, apiCalls };
}

for (const { path, heading } of PAGES) {
  test(`${path} works with no API`, async ({ page }) => {
    const { errors, apiCalls } = await open(page, path);
    await expect(page.getByRole("heading", { level: 1 })).toContainText(heading);
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("alert")).toHaveCount(0); // no section failed to load
    expect(errors).toEqual([]);
    expect(apiCalls).toEqual([]);
  });

  test(`${path} has no horizontal scroll`, async ({ page }) => {
    await open(page, path);
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });

  for (const theme of ["dark", "light"]) {
    test(`${path} has no serious accessibility violations (${theme})`, async ({ page }) => {
      await page.addInitScript((t) => localStorage.setItem("qd-theme", t), theme);
      await open(page, path);
      await page.waitForLoadState("networkidle");
      const results = await new AxeBuilder({ page }).exclude(".react-flow__renderer").analyze();
      const serious = results.violations
        .filter((v) => v.impact === "serious" || v.impact === "critical")
        .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(", ")}`);
      expect(serious).toEqual([]);
    });
  }
}

test("the status pill says results are precomputed", async ({ page, isMobile }) => {
  test.skip(isMobile, "the pill is hidden on small screens");
  await open(page, "/");
  await expect(page.getByText("Precomputed")).toBeVisible();
});

test("keyboard: skip link, then the main navigation", async ({ page, isMobile }) => {
  test.skip(isMobile, "the desktop navigation is hidden on phones; the menu test covers it");
  await open(page, "/");
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await expect(skip).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("main")).toBeFocused();

  await page.goto("/#/");
  const nav = page.getByRole("navigation", { name: "Main" });
  await nav.getByRole("link", { name: "Results" }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#\/results$/);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("One test run");
});

test("phone: the menu opens and navigates", async ({ page, isMobile }) => {
  test.skip(!isMobile, "phone only");
  await open(page, "/");
  await page.getByRole("button", { name: "Open menu" }).click();
  await page.locator("#mobile-nav").getByRole("link", { name: "Workloads" }).click();
  await expect(page).toHaveURL(/#\/workloads$/);
  await expect(page.locator("#mobile-nav")).toHaveCount(0);
});

test("keyboard: workload sliders move with the arrow keys", async ({ page }) => {
  await open(page, "/workloads");
  const share = page.getByRole("slider", { name: "Reads' share of workload time" });
  await expect(share).toHaveAttribute("aria-valuetext", "50% reads");
  await share.focus();
  await page.keyboard.press("ArrowRight");
  await expect(share).toHaveAttribute("aria-valuetext", "60% reads");
  await page.keyboard.press("Home");
  await expect(share).toHaveAttribute("aria-valuetext", "10% reads");
  await expect(page.getByRole("heading", { name: "Measured replays" })).toHaveCount(1);
  await expect(page.getByText("Verified", { exact: false }).first()).toBeVisible();
});

test("keyboard: results tabs follow the arrow keys", async ({ page }) => {
  await open(page, "/results");
  const all = page.getByRole("tab", { name: "All test queries" });
  await all.focus();
  await page.keyboard.press("ArrowRight");
  const synthetic = page.getByRole("tab", { name: "Synthetic (held-out schemas)" });
  await expect(synthetic).toBeFocused();
  await expect(synthetic).toHaveAttribute("aria-selected", "true");
});

test("playground: every database loads and a query can be chosen", async ({ page }) => {
  await open(page, "/playground");
  const select = page.getByLabel("Database", { exact: true });
  await expect(select.locator("option")).not.toHaveCount(0);
  const options = await select.locator("option").allTextContents();
  expect(options.length).toBeGreaterThanOrEqual(5);
  for (const name of options) {
    await select.selectOption({ label: name });
    await expect(page.locator("#query-title")).toBeVisible();
  }
  const list = page.getByRole("navigation", { name: /Queries in/ });
  const second = list.getByRole("button").nth(1);
  const id = (await second.locator("span.font-mono").textContent())!;
  await second.click();
  await expect(page.locator("#query-title")).toHaveText(id);
  await expect(page).toHaveURL(new RegExp(`q=${id}`));
});

test("playground: the plan outline is reachable without the diagram", async ({ page }) => {
  await open(page, "/playground");
  await page.getByRole("button", { name: "outline" }).click();
  await expect(page.locator("ul li").filter({ hasText: "rows" }).first()).toBeVisible();
});
