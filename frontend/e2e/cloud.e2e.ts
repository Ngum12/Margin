import { expect, test, type Page } from "@playwright/test";

async function signIn(page: Page, username: string) {
  await page.goto("/signin");
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill("correct-horse-battery");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByLabel("Username")).toBeHidden();
}

test("an administrator pauses and resumes cloud marking, in English and French", async ({
  page,
}) => {
  await signIn(page, "admin");
  await page.goto("/settings");
  const cloud = page.locator("#cloud");
  // The real server: this test installation has no cloud marker, no key and no budget.
  await expect(cloud.getByRole("heading", { name: "AI Model & Spending" })).toBeVisible();
  await expect(cloud.getByText("Not configured").first()).toBeVisible();
  await expect(cloud.locator("input[type=password]")).toHaveCount(0);
  await cloud.getByRole("button", { name: "Pause cloud marking" }).click();
  await expect(cloud.getByRole("button", { name: "Resume cloud marking" })).toBeVisible();
  await page.reload();
  await cloud.getByRole("button", { name: "Resume cloud marking" }).click();
  await expect(cloud.getByRole("button", { name: "Pause cloud marking" })).toBeVisible();

  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByLabel("Language").first().selectOption("fr");
  await expect(cloud.getByRole("heading", { name: "Modèle d'IA et dépenses" })).toBeVisible();
  await expect(
    cloud.getByRole("button", { name: "Suspendre la correction en ligne" }),
  ).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await page.getByLabel("Langue").first().selectOption("en");
});

test("an administrator authorises an amount and sees it was recorded", async ({ page }) => {
  let info = {
    provider: "openai",
    model: "gpt-6-luna",
    state: "not_authorised",
    key_configured: true,
    simulated: false,
    paused: false,
    price_input: 0.125,
    price_output: 0.5,
    request_ceiling: 0.006024,
    limit: 0,
    spent: 0,
    pending: 0,
    unconfirmed: 0,
    unconfirmed_requests: 0,
    remaining: 0,
    requests: 0,
    waiting_jobs: 0,
    last_problem: null,
    last_problem_at: null,
    history: [] as object[],
  };
  await page.route("**/api/cloud", (route) => route.fulfill({ json: info }));
  await page.route("**/api/cloud/budget", async (route) => {
    expect(route.request().postDataJSON()).toEqual({
      limit_usd: "5.00",
      expected_usd: "0.00",
      confirm: true,
    });
    info = { ...info, state: "ready", limit: 5, remaining: 5 };
    await route.fulfill({ json: info });
  });
  await signIn(page, "admin");
  await page.goto("/settings");
  const cloud = page.locator("#cloud");
  await cloud.getByLabel(/New authorised total/).fill("5");
  const authorise = cloud.getByRole("button", { name: /^Authorise USD/ });
  await expect(authorise).toBeDisabled();
  await cloud.getByRole("checkbox", { name: /in total/ }).check();
  await authorise.click();
  await expect(cloud.getByText(/^Ready\./)).toBeVisible();
});

test("a teacher does not see spending controls", async ({ page }) => {
  await signIn(page, "alice");
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Settings", exact: true })).toBeVisible();
  await expect(page.locator("#cloud")).toHaveCount(0);
  expect((await page.request.get("/api/cloud")).status()).toBe(403);
});
