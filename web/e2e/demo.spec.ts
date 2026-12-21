import { expect, test } from "@playwright/test";

// The demo story from the spec, end to end: real Python server, built UI, fake probe backend.
test("Hotel Wi-Fi demo reaches the captive-portal verdict", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Diagnose", level: 1 })).toBeVisible();

  await page.getByRole("radio", { name: /Hotel Wi-Fi/ }).check();
  await page.getByRole("button", { name: "Start diagnosis" }).click();

  // Probability bars appear with numbers.
  await expect(page.getByRole("list", { name: /Possible causes/ })).toBeVisible();

  // The verdict.
  const verdict = page.getByRole("region", { name: /This network needs you to sign in/ });
  await expect(verdict).toBeVisible({ timeout: 30_000 });
  await expect(verdict).toContainText("Network needs a sign-in page");
  await expect(verdict).toContainText("correct.");

  // "Why this test?" explains the first choice with information-gain numbers.
  await page.getByRole("button", { name: "Why this test?" }).first().click();
  await expect(page.getByRole("region", { name: /was chosen/ }).first()).toContainText("Bits per second");

  // One click copies a ticket-ready (redacted) report.
  await page.getByRole("button", { name: "Copy ticket report" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Report copied" })).toBeVisible();
  const clipboard = await page.evaluate(() => navigator.clipboard.readText());
  expect(clipboard).toContain("# Network diagnosis report");
  expect(clipboard).not.toContain("LAPTOP-7Q2M");
});
