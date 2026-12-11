import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { expect, test } from "@playwright/test";

import { signUp, uniqueEmail } from "./fixtures";

/** A real 4-second 640×360 H.264/AAC clip, made with FFmpeg for the test. */
function clip(): Buffer {
  const out = join(mkdtempSync(join(tmpdir(), "e2e-media-")), "interview.mp4");
  execFileSync("ffmpeg", [
    "-hide_banner", "-loglevel", "error", "-y",
    "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
    "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000",
    "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", out,
  ]); // prettier-ignore
  return readFileSync(out);
}

/** Phase 2a: a recording becomes a playable, checked media item with waveform and thumbnails. */
test("add a recording, play and seek it, see what was made from it", async ({ page }) => {
  await signUp(page, uniqueEmail("media"), "Clip Studio");
  await page.getByRole("link", { name: "Media", exact: true }).click();
  await expect(page.getByText("No media yet")).toBeVisible();
  const upload = page.getByRole("button", { name: "Upload video or audio" });
  await expect(upload).toBeEnabled();

  await page.locator("#media-input").setInputFiles({ name: "interview.mp4", mimeType: "video/mp4", buffer: clip() });
  const adding = page.getByRole("list", { name: "Media being added" });
  await expect(adding.getByText("Ready")).toBeVisible({ timeout: 60_000 });
  await expect(adding.getByText("0:04")).toBeVisible();

  const row = page.getByRole("row", { name: /interview\.mp4/ });
  await expect(row.getByText("640×360 · 25 fps")).toBeVisible();
  await row.getByRole("link", { name: "interview.mp4" }).click();

  const video = page.locator("video");
  await expect(video).toHaveJSProperty("readyState", 4, { timeout: 15_000 });
  const wave = page.getByRole("slider", { name: "Position in the recording" });
  await wave.focus();
  await page.keyboard.press("ArrowRight");
  await expect(wave).toHaveAttribute("aria-valuenow", "4"); // 5 s step, clamped to the end
  await page.getByRole("button", { name: "Go to 0:02" }).click();
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => Math.round(v.currentTime))).toBe(2);

  const derived = page.getByRole("table").last();
  await expect(derived.getByRole("row", { name: /Playback copy.*640×360 · H264 · AAC/ })).toBeVisible();
  await expect(derived.getByRole("row", { name: /Speech audio.*16 kHz, 1 ch/ })).toBeVisible();
  await expect(derived.getByRole("row", { name: /Thumbnail grid.*4 frames, every 1 s/ })).toBeVisible();

  await page.getByRole("button", { name: "Remove" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove media" }).click();
  await expect(page).toHaveURL(/\/media$/);
  await expect(page.getByText("No media yet")).toBeVisible();
});
