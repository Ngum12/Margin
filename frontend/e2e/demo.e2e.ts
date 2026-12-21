import { expect, test } from "@playwright/test";

test("the public tour uses no API and actually paints the sample", async ({ page }) => {
  const calls: string[] = [];
  page.on("request", (r) => {
    if (new URL(r.url()).pathname.startsWith("/api/")) calls.push(r.url());
  });
  await page.goto("/demo");
  await page.getByRole("button", { name: "View marking guide" }).click();
  await page.getByRole("button", { name: "Approve sample guide" }).click();
  await page.getByRole("button", { name: "Run virtual pen" }).click();
  await page.getByRole("button", { name: "Show final marks" }).click();
  await expect(page.getByText("Pass complete")).toBeVisible();
  const ink = await page.locator("canvas").evaluate((canvas: HTMLCanvasElement) => {
    const pixels = canvas.getContext("2d")?.getImageData(0, 0, 1260, 1782).data;
    let count = 0;
    if (pixels)
      for (let i = 0; i < pixels.length; i += 4)
        if (pixels[i] === 195 && pixels[i + 1] === 21 && pixels[i + 2] === 46) count++;
    return count;
  });
  expect(ink).toBeGreaterThan(500);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole("button", { name: "Français" }).click();
  await expect(page.getByRole("heading", { name: "Suivre le stylo" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  expect(calls).toEqual([]);
});

test("the teacher dashboard separates the mock worker from automatic marking", async ({ page }) => {
  await page.goto("/signin");
  await page.getByLabel("Username").fill("alice");
  await page.getByLabel("Password").fill("correct-horse-battery");
  await page.getByRole("button", { name: "Sign in" }).click();
  const station = page.getByRole("region", { name: "Virtual F100C1" });
  await expect(station.getByText("Test model")).toBeVisible();
  await expect(station.getByText("Simulation only")).toBeVisible();
  await station.getByRole("link", { name: "Try the paper demo" }).click();
  await expect(page.getByRole("heading", { name: "Prepare the class" })).toBeVisible();
});

test("school dashboard shows an announced API retirement alongside the active marker", async ({
  page,
}) => {
  await page.route("**/api/system/status", async (route) => {
    await route.fulfill({
      json: {
        worker_online: true,
        ai_backend: "openai",
        model_server_reachable: true,
        reader_model: "school-reader",
        reader_model_installed: true,
        marker_model: "gpt-6-luna",
        marker_model_installed: true,
        marker_shutdown_date: "2032-01-01",
      },
    });
  });
  await page.route("**/api/station", async (route) => {
    await route.fulfill({
      json: {
        worker: true,
        local: true,
        inbox: false,
        printer: false,
        physical_pen: false,
        queues: [],
      },
    });
  });
  await page.goto("/signin");
  await page.getByLabel("Username").fill("alice");
  await page.getByLabel("Password").fill("correct-horse-battery");
  await page.getByRole("button", { name: "Sign in" }).click();
  const station = page.getByRole("region", { name: "Virtual F100C1" });
  await expect(station.getByText("OpenAI · gpt-6-luna accessible")).toBeVisible();
  await expect(station.getByRole("status")).toContainText("shut down on 2032-01-01");
  await expect(station.getByText(/cropped answer boxes/)).toBeVisible();
  await expect(station.getByText("Test model")).toHaveCount(0);
});
