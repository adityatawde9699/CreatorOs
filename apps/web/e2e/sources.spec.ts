import { expect, request, test } from "@playwright/test";

import { API_URL, PASSWORD, signUp, uniqueEmail } from "./fixtures";

const GUIDE = `# Heat Guide

Cities are warmer than the countryside at night.

## Measuring temperatures

Place each sensor two metres above the ground. Record the temperature every ten minutes.

## Trees

Street trees cool dense districts. Shade lowers surface temperatures during heatwaves.
`;

/** Phase 1a: a document becomes structured, searchable evidence, and stays in its workspace. */
test("add a source, browse its outline, search its passages, remove it", async ({ page }) => {
  const email = uniqueEmail("sources");
  await signUp(page, email, "Evidence Studio");
  await page.getByRole("link", { name: "Sources" }).click();
  await expect(page.getByRole("heading", { name: "Sources", exact: true })).toBeVisible();
  await expect(page.getByText("No sources yet")).toBeVisible();

  // Upload → file check → source created → indexing job, all shown live.
  await page.locator("#source-input").setInputFiles({
    name: "heat-guide.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(GUIDE),
  });
  const adding = page.getByRole("list", { name: "Sources being added" });
  await expect(adding.getByText("Ready")).toBeVisible();
  await expect(adding.getByText("3 passages")).toBeVisible();

  const row = page.getByRole("row", { name: /Heat Guide/ });
  await expect(row.getByText("Ready")).toBeVisible();
  await expect(row.getByRole("cell", { name: "3", exact: true })).toHaveCount(2); // sections, passages

  // Keyword search across sources, with the passage's section shown.
  await page.getByLabel("Search passages").fill("street trees");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByText("Keyword search only")).toBeVisible();
  const results = page.locator(".result-list > li");
  await expect(results.first()).toContainText("Trees");
  await expect(results.first()).toContainText("Street trees cool dense districts.");
  await expect(results.first()).toContainText("Keyword rank 1");

  // The source page shows the outline; a section shows its exact passages.
  await row.getByRole("link", { name: "Heat Guide" }).click();
  await expect(page.getByRole("heading", { name: "Heat Guide", exact: true })).toBeVisible();
  await expect(page.getByText("3 sections · 3 passages · parsed with markdown/1")).toBeVisible();
  const outline = page.getByRole("navigation", { name: "Document outline" });
  await outline.getByRole("button", { name: "Measuring temperatures" }).click();
  await expect(outline.getByRole("button", { name: "Measuring temperatures" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  const passages = page.getByRole("region", { name: "Passages" });
  await expect(passages.getByText("Place each sensor two metres above the ground.")).toBeVisible();
  await expect(passages.getByText("Street trees")).toHaveCount(0);
  await expect(page.getByText(/Semantic search.*/).first()).toBeVisible();
  await expect(page.getByText("Off: it needs AI enabled and an embedding provider")).toBeVisible();
  // Claims (1b) need a language model; without one the panel says so and offers no button.
  const claimsPanel = page.getByRole("region", { name: "Claims" });
  await expect(claimsPanel.getByText("Claim extraction needs AI enabled and a language model")).toBeVisible();
  await expect(claimsPanel.getByRole("button", { name: "Extract claims" })).toHaveCount(0);

  // Find the source id through the API; another account gets 404 for it.
  const owner = await request.newContext();
  const login = await owner.post(`${API_URL}/auth/login`, { data: { email, password: PASSWORD } });
  const token = (await login.json()).access_token as string;
  const listed = (await (
    await owner.get(`${API_URL}/sources`, { headers: { Authorization: `Bearer ${token}` } })
  ).json()) as { id: string; file_id: string }[];
  const sourceId = listed[0].id;
  expect(page.url()).toContain(`/sources/${sourceId}`);

  const other = await request.newContext();
  const signup = await other.post(`${API_URL}/auth/signup`, {
    data: { email: uniqueEmail("snoop"), password: PASSWORD, display_name: "Snoop", workspace_name: "Other" },
  });
  const auth = { headers: { Authorization: `Bearer ${(await signup.json()).access_token}` } };
  expect((await other.get(`${API_URL}/sources/${sourceId}`, auth)).status()).toBe(404);
  expect((await other.get(`${API_URL}/sources/${sourceId}/claims`, auth)).status()).toBe(404);
  const search = await other.post(`${API_URL}/sources/search`, { ...auth, data: { query: "trees" } });
  expect((await search.json()).passages).toEqual([]);

  // The file can't be deleted while a source uses it.
  await page.getByRole("link", { name: "Files" }).click();
  const fileRow = page.getByRole("row", { name: /heat-guide\.md/ });
  await fileRow.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete file" }).click();
  await expect(page.getByText("This file is used by a source. Remove the source first.")).toBeVisible();
  await expect(fileRow).toBeVisible();

  // Removing the source keeps the file.
  await page.getByRole("link", { name: "Sources" }).click();
  await page.getByRole("row", { name: /Heat Guide/ }).getByRole("button", { name: "Remove" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove source" }).click();
  await expect(page.getByText("No sources yet")).toBeVisible();
  // …and it can be added again from the uploaded file.
  await page.getByLabel("Or use an uploaded document").selectOption({ label: "heat-guide.md" });
  await page.getByRole("button", { name: "Add as source" }).click();
  await expect(adding.getByText("Ready")).toBeVisible();
});
