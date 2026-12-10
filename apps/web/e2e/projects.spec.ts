import { expect, request, test } from "@playwright/test";

import { API_URL, PASSWORD, signUp, uniqueEmail } from "./fixtures";

/** Phase 1c without a model: a project is created, explains what it needs, and stays in its workspace. */
test("create a project; a source needs extracted claims; other workspaces get 404", async ({ page }) => {
  const email = uniqueEmail("projects");
  await signUp(page, email, "Content Studio");

  // A ready source to offer to the project.
  await page.getByRole("link", { name: "Sources" }).click();
  // Wait for the page to be interactive before choosing a file, or the choice is lost.
  await expect(page.getByText("No sources yet")).toBeVisible();
  await page.locator("#source-input").setInputFiles({
    name: "trees.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("# Trees\n\nStreet trees cool dense districts during heatwaves.\n"),
  });
  await expect(page.getByRole("row", { name: /Trees/ }).getByText("Ready")).toBeVisible();

  await page.getByRole("link", { name: "Projects" }).click();
  await expect(page.getByRole("heading", { name: "Projects", exact: true })).toBeVisible();
  await expect(page.getByText("No projects yet.")).toBeVisible();
  await page.getByLabel("Title").fill("Cooler streets");
  await page.getByLabel("Brief").fill("Explain why cities plant trees.");
  await page.getByLabel("Audience").selectOption("general");
  await page.getByRole("button", { name: "Create project" }).click();

  await expect(page.getByRole("heading", { name: "Cooler streets", exact: true })).toBeVisible();
  await expect(page.getByText("Explain why cities plant trees.")).toBeVisible();
  await expect(page.getByText("Planning and writing need AI enabled and a language model")).toBeVisible();
  await expect(page.getByText("No sources yet.")).toBeVisible();
  await expect(page.getByText("Make a plan first")).toBeVisible();
  // No claims yet, so there is nothing to plan, by hand or with AI.
  await expect(page.getByRole("button", { name: /Plan with AI|Write plan/ })).toHaveCount(0);

  // The source has no extracted claims, so the API refuses it and the page says why.
  await page.getByLabel("Source to add").selectOption({ label: "Trees" });
  await page.getByRole("button", { name: "Add source" }).click();
  await expect(page.getByText(/Extract claims/)).toBeVisible();
  await expect(page.getByText("No sources yet.")).toBeVisible();

  // The list shows the project; another workspace cannot see it.
  const projectId = page.url().split("/projects/")[1];
  await page.getByRole("link", { name: "Projects" }).first().click();
  await expect(page.getByRole("link", { name: "Cooler streets" })).toBeVisible();

  const other = await request.newContext();
  const signup = await other.post(`${API_URL}/auth/signup`, {
    data: { email: uniqueEmail("snoop"), password: PASSWORD, display_name: "Snoop", workspace_name: "Other" },
  });
  const auth = { headers: { Authorization: `Bearer ${(await signup.json()).access_token}` } };
  expect((await other.get(`${API_URL}/projects/${projectId}`, auth)).status()).toBe(404);
  expect((await other.get(`${API_URL}/projects/${projectId}/claims`, auth)).status()).toBe(404);
  expect(await (await other.get(`${API_URL}/projects`, auth)).json()).toEqual([]);
});
