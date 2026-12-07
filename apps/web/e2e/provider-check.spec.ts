import { expect, test } from "@playwright/test";

import { signUp, uniqueEmail } from "./fixtures";

/**
 * Adds a self-hosted llama.cpp provider in the UI and runs its live check (one real call,
 * no cost). Opt-in: set E2E_LLAMACPP_URL (e.g. http://127.0.0.1:8093/v1) to a running
 * `llama-server` with an instruction-tuned model.
 */
const url = process.env.E2E_LLAMACPP_URL;

test("add a self-hosted provider and check it live", async ({ page }) => {
  test.skip(!url, "set E2E_LLAMACPP_URL to run");
  test.setTimeout(180_000);
  await signUp(page, uniqueEmail("llm"), "Local AI");
  await page.getByRole("link", { name: "AI providers" }).click();

  const ai = page.getByRole("region", { name: "AI features" });
  await ai.getByRole("button", { name: "Turn AI on…" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Turn on" }).click();
  await expect(ai.getByText("On", { exact: true })).toBeVisible();

  const form = page.getByRole("region", { name: "Add a provider" });
  await form.getByLabel("Provider", { exact: true }).selectOption({ label: "llama.cpp server (self-hosted)" });
  await form.getByLabel("Model ID").fill("local-model");
  await form.getByLabel("Base URL").fill(url!);
  await expect(form.getByText("Your llama.cpp server")).toBeVisible();
  await form.getByRole("button", { name: "Add provider" }).click();
  await expect(form.getByText("llama.cpp server (self-hosted) added.")).toBeVisible();

  const row = page.getByRole("row", { name: /llama\.cpp server/ });
  await expect(row.getByText("None needed")).toBeVisible();
  await row.getByRole("button", { name: "Check" }).click();
  await expect(row.getByText("Works")).toBeVisible({ timeout: 150_000 });
  await expect(row.getByText(/\d+ in \/ \d+ out tokens · est\. \$0\.00/)).toBeVisible();
});
