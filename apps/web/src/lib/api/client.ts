import createClient from "openapi-fetch";

import { API_URL, accessToken, refreshSession } from "../session";
import type { paths } from "./schema";

/** Adds the bearer token; on a 401, refreshes once and retries the request. */
async function authFetch(request: Request): Promise<Response> {
  try {
    return await sendWithToken(request);
  } catch (error) {
    // fetch rejects only when no response arrived (API down, network lost, CORS refused).
    // Callers read this like any other error body instead of an unhandled rejection.
    if (!(error instanceof TypeError)) throw error;
    return Response.json(
      { detail: `Cannot reach the CreatorOS API at ${API_URL}. Check that it is running.` },
      { status: 503 },
    );
  }
}

async function sendWithToken(request: Request): Promise<Response> {
  const retry = request.clone();
  const token = await accessToken();
  if (token) request.headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(request);
  if (response.status !== 401 || !token) return response;
  const renewed = await refreshSession();
  if (!renewed) return response;
  retry.headers.set("Authorization", `Bearer ${renewed.accessToken}`);
  return fetch(retry);
}

export const api = createClient<paths>({
  baseUrl: API_URL,
  credentials: "include",
  fetch: authFetch,
});

/** A readable message from a FastAPI error body. */
export function errorMessage(error: unknown, fallback = "Something went wrong."): string {
  if (error && typeof error === "object" && "detail" in error) {
    const detail = (error as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: string; loc?: unknown[] };
      const field = Array.isArray(first.loc) ? first.loc.slice(1).join(".") : "";
      return first.msg ? (field ? `${field}: ${first.msg}` : first.msg) : fallback;
    }
  }
  return fallback;
}
