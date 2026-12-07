import { api, errorMessage } from "./api/client";
import type { FileOut, UploadPolicy } from "./api/types";

export type Purpose = "document" | "media" | "image";

export class UploadFailed extends Error {}

export function extensionOf(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot).toLowerCase() : "";
}

/** The purpose the server accepts this file for, from its extension and size limit. */
export function purposeFor(file: File, policy: UploadPolicy): Purpose {
  const ext = extensionOf(file.name);
  const match = policy.purposes.find((p) => p.extensions.includes(ext));
  if (!match) {
    const all = policy.purposes.flatMap((p) => p.extensions).join(", ");
    throw new UploadFailed(`${file.name}: unsupported file type. Allowed: ${all}`);
  }
  if (file.size > match.max_bytes) {
    throw new UploadFailed(`${file.name} is larger than the ${match.purpose} limit.`);
  }
  if (file.size === 0) throw new UploadFailed(`${file.name} is empty.`);
  return match.purpose as Purpose;
}

/** PUT bytes to a presigned URL with progress; resolves to the response's ETag. */
function put(
  url: string,
  body: Blob,
  headers: Record<string, string>,
  onProgress: (loaded: number) => void,
  signal: AbortSignal,
): Promise<string | null> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    for (const [k, v] of Object.entries(headers)) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => onProgress(e.loaded);
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve(xhr.getResponseHeader("ETag"))
        : reject(new UploadFailed(`Storage rejected the upload (HTTP ${xhr.status}).`));
    xhr.onerror = () => reject(new UploadFailed("Network error while uploading."));
    xhr.onabort = () => reject(new UploadFailed("Upload cancelled."));
    signal.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(body);
  });
}

const PART_CONCURRENCY = 3;
const PART_URL_BATCH = 100;

/**
 * Upload a file straight to object storage. Bytes never pass through the API.
 * `onProgress` receives a fraction in [0, 1] of bytes sent.
 */
export async function uploadFile(
  file: File,
  policy: UploadPolicy,
  onProgress: (fraction: number) => void,
  signal: AbortSignal,
): Promise<FileOut> {
  const purpose = purposeFor(file, policy);
  const created = await api.POST("/files/uploads", {
    body: {
      filename: file.name,
      size_bytes: file.size,
      purpose,
      content_type: file.type || "application/octet-stream",
    },
  });
  if (!created.data) throw new UploadFailed(errorMessage(created.error, "Could not start upload."));
  const { file: record, upload } = created.data;
  const fileId = record.id;
  const path = { params: { path: { file_id: fileId } } };

  try {
    if (upload.method === "single") {
      await put(upload.url!, file, upload.headers ?? {}, (n) => onProgress(n / file.size), signal);
      const done = await api.POST("/files/{file_id}/complete", { ...path, body: {} });
      if (!done.data) throw new UploadFailed(errorMessage(done.error));
      return done.data;
    }

    const partSize = upload.part_size!;
    const count = upload.part_count!;
    const loaded = new Array<number>(count).fill(0);
    const report = () => onProgress(loaded.reduce((a, b) => a + b, 0) / file.size);
    const etags: { part_number: number; etag: string }[] = [];

    for (let start = 1; start <= count; start += PART_URL_BATCH) {
      const numbers = Array.from(
        { length: Math.min(PART_URL_BATCH, count - start + 1) },
        (_, i) => start + i,
      );
      const urls = await api.POST("/files/{file_id}/parts", {
        ...path,
        body: { part_numbers: numbers },
      });
      if (!urls.data) throw new UploadFailed(errorMessage(urls.error));
      const queue = [...urls.data];
      const worker = async () => {
        for (let next = queue.shift(); next; next = queue.shift()) {
          const { part_number, url } = next;
          const blob = file.slice((part_number - 1) * partSize, part_number * partSize);
          const etag = await put(
            url,
            blob,
            {},
            (n) => {
              loaded[part_number - 1] = n;
              report();
            },
            signal,
          );
          if (!etag) throw new UploadFailed("Storage did not return a part checksum (ETag).");
          etags.push({ part_number, etag });
        }
      };
      await Promise.all(Array.from({ length: PART_CONCURRENCY }, worker));
    }

    etags.sort((a, b) => a.part_number - b.part_number);
    const done = await api.POST("/files/{file_id}/complete", { ...path, body: { parts: etags } });
    if (!done.data) throw new UploadFailed(errorMessage(done.error));
    return done.data;
  } catch (err) {
    // Release the server-side upload (and any stored parts); best effort.
    await api.POST("/files/{file_id}/abort", path).catch(() => undefined);
    throw err;
  }
}
