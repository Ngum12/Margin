// v10 browser walkthrough of the teacher-approved guide, against the seed in
// scripts/e2e_server.py: exam 3 ("Guide walkthrough") has a saved guide nobody approved.

import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const PASSWORD = "correct-horse-battery";

async function signIn(page: Page) {
  await page.goto("/signin");
  await page.getByLabel("Username").fill("alice");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  const heading = page.getByRole("heading", {
    level: 1,
    name: /^(Today’s marking|À faire aujourd'hui)$/,
  });
  await expect(heading).toBeVisible();
  if ((await heading.textContent()) !== "Today’s marking") {
    await page.getByLabel("Langue").selectOption("en");
  }
  await expect(page.getByRole("heading", { name: "Today’s marking" })).toBeVisible();
}

test("a teacher approves only the exact guide on screen", async ({ page, browser }) => {
  await signIn(page);
  await page.goto("/exams/3");
  await expect(page.getByText(/Not approved yet/)).toBeVisible();
  await expect(page.getByText(/never approve it/)).toBeVisible();
  const approve = page.getByRole("button", { name: "Approve this guide" });
  await expect(approve).toBeDisabled();

  // Another tab edits and saves the guide after this page was shown.
  const other = await browser.newContext();
  const tab = await other.newPage();
  await signIn(tab);
  await tab.goto("/exams/3");
  const description = tab.getByLabel("Mark scheme point").nth(1);
  await expect(description).toHaveValue("Malleable");
  await description.fill("Malleable metal");
  await tab.getByRole("button", { name: "Save mark scheme" }).click();
  await expect(tab.getByText("Mark scheme saved.")).toBeVisible();
  await other.close();

  // The first tab's approval names the digest it showed: refused, nothing approved.
  await page.getByRole("checkbox", { name: /I have checked every criterion/ }).check();
  await approve.click();
  await expect(page.getByText(/The guide changed since this page was shown/)).toBeVisible();
  await expect(page.getByText(/Not approved yet/)).toBeVisible();

  // Reload shows the saved change; the teacher reviews it and approves that revision.
  await page.reload();
  await expect(page.getByLabel("Mark scheme point").nth(1)).toHaveValue("Malleable metal");
  await page.getByRole("checkbox", { name: /I have checked every criterion/ }).check();
  await page.getByRole("button", { name: "Approve this guide" }).click();
  await expect(page.getByText("Guide approved.")).toBeVisible();
  await expect(page.getByText(/Approved\. Margin grades only with this revision/)).toBeVisible();
  await expect(page.getByText(/Approved by .* on /)).toBeVisible();
});

test("the approval panel works in French on a small screen", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 });
  await signIn(page);
  await page.getByLabel("Language").selectOption("fr");
  await page.goto("/exams/3");
  await expect(page.getByRole("heading", { name: "Approbation du barème" })).toBeVisible();
  await expect(page.getByText(/Approuvé\. Margin corrige uniquement/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  // Switch back on the home page: the exam page also has the exam's own language field, so a
  // label lookup there can match two selects and leave the shared teacher in French.
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "À faire aujourd'hui" })).toBeVisible();
  await page.getByLabel("Langue").selectOption("en");
  await expect(page.getByRole("heading", { name: "Today’s marking" })).toBeVisible();
});
