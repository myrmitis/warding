import { expect, test } from "@playwright/test";
import { beta, site } from "../src/data/site";

for (const javaScriptEnabled of [true, false]) {
  test.describe(javaScriptEnabled ? "Desktop" : "Without JavaScript", () => {
    test.use({ javaScriptEnabled });

    test("switching chats preserves each unsent draft", async ({ page }) => {
      await page.goto("/");
      const download = page.getByRole("link", { name: "Download for Mac" }).first();
      await expect(download).toBeInViewport();
      await expect(download).toHaveAttribute("href", beta.download);

      const codex = page.getByLabel("Codex example draft");
      const claude = page.getByLabel("Claude Code example draft");
      const submissions: string[] = [];
      page.on("request", request => {
        if (request.method() !== "GET" || request.url().includes("draft-")) {
          submissions.push(request.url());
        }
      });
      await expect(page.getByText("Nothing is sent").first()).toBeVisible();
      await expect(claude).toBeHidden();
      await codex.fill("draft-cart");
      await codex.press("Enter");
      await page.getByText("Review the API").click();
      await expect(codex).toBeHidden();
      await claude.fill("draft-filter");
      await page.getByText("Fix the cart total").click();
      await expect(codex).toHaveValue("draft-cart");
      await page.getByRole("radio", { name: /Codex/ }).press("ArrowRight");
      await expect(claude).toBeVisible();
      await expect(claude).toHaveValue("draft-filter");
      expect(submissions).toEqual([]);
    });
  });
}

test.describe("Phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, permissions: ["clipboard-read", "clipboard-write"] });

  test("copies the public Mac guide, not draft text", async ({ page }) => {
    await page.goto("/");
    const copy = page.getByRole("button", { name: "Copy Mac link" });
    await expect(copy).toBeInViewport();
    await page.getByLabel("Codex example draft").fill("personal note");
    await copy.click();
    await expect(page.getByText(/Link copied/)).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(site.domain + "/quickstart/");

    await page.getByRole("link", { name: "Signed & notarized" }).click();
    await expect(page.getByText(/signed by Myrmitis LLC and notarized by Apple/)).toBeVisible();
    await expect(page.getByText(/Your draft and original agent should still be there/)).toBeVisible();
  });
});

test("the review example sends a selected issue back to the author in either direction", async ({ page }) => {
  const writes: string[] = [];
  page.on("request", r => { if (r.method() !== "GET") writes.push(r.url()); });
  await page.goto("/");
  const review = page.getByRole("region", { name: "Second opinion" });
  for (const [author, reviewer] of [["Codex", "Claude Code"], ["Claude Code", "Codex"]]) {
    await expect(review.getByText(reviewer + " · Line 15")).toBeVisible();
    await review.getByRole("button", { name: "Send fix to " + author }).click();
    await expect(review.getByText("Back in the original " + author + " chat")).toBeVisible();
    await review.getByRole("button", { name: "Replay example" }).click();
    await review.getByRole("button", { name: "Swap roles" }).click();
  }
  expect(writes).toEqual([]);
  await review.getByRole("link").click();
  await expect(page.locator("#review")).toBeInViewport();
});

test("shows the handoff from one task to one review decision", async ({ page }) => {
  await page.goto("/");
  const tour = page.getByRole("region", { name: "Inside Warding" });
  for (const name of ["Pair a task", "Find what needs you", "Send back a fix"]) {
    const choice = tour.getByRole("button", { name });
    await choice.click();
    await expect(choice).toHaveAttribute("aria-pressed", "true");
    const shot = tour.locator("figure:visible img");
    await expect(shot).toHaveCount(1);
    await shot.scrollIntoViewIfNeeded();
    await expect.poll(() => shot.evaluate((el) => (el as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
  }
});

for (const width of [320, 390, 768, 1440]) {
  test(`the review is reachable from the hero at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.goto("/");
    const hero = page.getByRole("region", { name: site.reviewHeadline.join(" ") });
    const review = hero.getByRole("link", { name: "Try a review" });
    await expect(review).toBeInViewport();
    await expect(hero.getByRole("link", { name: "Download for Mac" })).toBeInViewport();
    await expect.poll(() => hero.locator("img.landscape").evaluate(el => (el as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await review.click();
    await expect(page.getByRole("region", { name: "Second opinion" })).toBeInViewport();
  });
}
