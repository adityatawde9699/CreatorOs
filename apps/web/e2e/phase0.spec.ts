import { readFileSync } from "node:fs";

import { expect, request, test } from "@playwright/test";

import { API_URL, PASSWORD, minimalPdf, signUp, uniqueEmail } from "./fixtures";

/** Phase 0 demo script, run in a real browser against the real stack. */
test("sign up, upload a PDF, watch it verified, see usage, isolate tenants", async ({ page }) => {
  const email = uniqueEmail("owner");
  await signUp(page, email, "E2E Studio");
  await expect(page.getByRole("heading", { name: "Files", exact: true })).toBeVisible();
  await expect(page.getByText("No files yet")).toBeVisible();

  // Upload goes straight to object storage, then the inspection job streams its progress.
  await page.locator("#file-input").setInputFiles({
    name: "paper.pdf",
    mimeType: "application/pdf",
    buffer: minimalPdf(),
  });
  const uploads = page.getByRole("list", { name: "Uploads in progress" });
  await expect(uploads.getByText("Verified")).toBeVisible();
  const row = page.getByRole("row", { name: /paper\.pdf/ });
  await expect(row.getByText("verified")).toBeVisible();
  await expect(row.getByText(/sha256 [0-9a-f]{12}/)).toBeVisible();

  // Download comes back byte-for-byte from storage through a short-lived link.
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    row.getByRole("button", { name: "Download" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("paper.pdf");
  const saved = await download.path();
  expect(readFileSync(saved).equals(minimalPdf())).toBe(true);

  // A file whose bytes don't match its extension is rejected, and its bytes deleted.
  await page.locator("#file-input").setInputFiles({
    name: "cover.png",
    mimeType: "image/png",
    buffer: Buffer.from("this is not an image"),
  });
  await expect(uploads.getByText("Rejected: File contents do not match its type.")).toBeVisible();

  // The job is listed as succeeded.
  await page.getByRole("link", { name: "Jobs" }).click();
  await expect(page.getByRole("heading", { name: "Jobs", exact: true })).toBeVisible();
  const jobRows = page.getByRole("row", { name: /Inspect file/ });
  await expect(jobRows).toHaveCount(2);
  await expect(jobRows.getByText("succeeded")).toHaveCount(2);

  // Usage shows the stored bytes, computed from usage records.
  await page.getByRole("link", { name: "Usage" }).click();
  const storage = page.getByRole("row", { name: /Storage/ });
  await expect(storage).toBeVisible();
  await expect(storage.getByText(`${minimalPdf().length} B`)).toBeVisible();

  // Find the file id through the API, as the owner.
  const owner = await request.newContext();
  const login = await owner.post(`${API_URL}/auth/login`, { data: { email, password: PASSWORD } });
  const ownerToken = (await login.json()).access_token as string;
  const files = await owner.get(`${API_URL}/files`, { headers: { Authorization: `Bearer ${ownerToken}` } });
  const listed = (await files.json()) as { id: string; filename: string }[];
  const file = listed.find((f) => f.filename === "paper.pdf")!;
  expect(file).toBeTruthy();

  // A second account cannot see it, even with the exact id.
  const other = await request.newContext();
  const signup = await other.post(`${API_URL}/auth/signup`, {
    data: {
      email: uniqueEmail("intruder"),
      password: PASSWORD,
      display_name: "Intruder",
      workspace_name: "Elsewhere",
    },
  });
  const otherToken = (await signup.json()).access_token as string;
  const auth = { headers: { Authorization: `Bearer ${otherToken}` } };
  expect((await other.get(`${API_URL}/files/${file.id}`, auth)).status()).toBe(404);
  expect((await other.get(`${API_URL}/files/${file.id}/download`, auth)).status()).toBe(404);
  expect(await (await other.get(`${API_URL}/files`, auth)).json()).toEqual([]);
});

test("session survives a reload; sign out ends it", async ({ page }) => {
  await signUp(page, uniqueEmail("reload"), "Reload Studio");
  await page.reload(); // access token was only in memory: the refresh cookie restores it
  await expect(page.getByRole("heading", { name: "Files", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.waitForURL("**/login");
  await page.goto("/files");
  await page.waitForURL("**/login");
});

test("signing out and back in opens the app, also as someone else", async ({ page }) => {
  const first = uniqueEmail("again");
  const second = uniqueEmail("other");
  const signOut = page.getByRole("button", { name: "Sign out" });
  await signUp(page, first, "First Studio");
  await signOut.click();
  await page.waitForURL("**/login");
  await expect(page.getByLabel("Password")).toHaveValue("");

  await page.getByLabel("Email").fill(first);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(first)).toBeVisible();
  await expect(page).toHaveURL(/\/files$/);

  await signOut.click();
  await page.waitForURL("**/login");
  await page.getByRole("link", { name: "Create an account" }).click();
  await page.getByLabel("Your name").fill("Someone Else");
  await page.getByLabel("Email").fill(second);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByLabel("Workspace name").fill("Second Studio");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByText(second)).toBeVisible();
  await expect(page.getByText(first)).toHaveCount(0);

  await page.goto("/login"); // already signed in
  await page.waitForURL("**/files");
});

test("AI is off until an owner confirms; budget can be set", async ({ page }) => {
  await signUp(page, uniqueEmail("ai"), "AI Studio");
  await page.getByRole("link", { name: "AI providers" }).click();
  const card = page.getByRole("region", { name: "AI features" });
  await expect(card.getByText("Off", { exact: true })).toBeVisible();
  await card.getByRole("button", { name: "Turn AI on…" }).click();
  const dialog = page.getByRole("dialog", { name: "Turn on AI features?" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Turn on" }).click();
  await expect(card.getByText("On", { exact: true })).toBeVisible();
  await card.getByLabel("Monthly AI budget (USD)").fill("12.50");
  await card.getByRole("button", { name: "Save limit" }).click();
  await expect(card.getByText("Saved.")).toBeVisible();
  await expect(card.getByText("of $12.50")).toBeVisible();
});

test("theme can be switched and the shell is keyboard navigable", async ({ page }) => {
  await signUp(page, uniqueEmail("a11y"), "Keys Studio");
  await page.getByLabel("Theme").selectOption("dark");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("heading", { name: "Files", exact: true })).toBeVisible();

  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await expect(skip).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#main")).toBeFocused();
});
