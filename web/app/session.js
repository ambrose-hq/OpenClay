"use client";
// Calls to the API's sign-in routes. Same-origin requests carry the session cookie.
export async function call(path, body, method = body === undefined ? "GET" : "POST") {
  const res = await fetch("/api/v1" + path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    const error = new Error(
      typeof data?.detail === "string" ? data.detail : "Request failed (" + res.status + ")",
    );
    error.status = res.status;
    throw error;
  }
  return data;
}

// The API answers 401 "Authentication disabled" when it runs without sign-in.
export const signedOut = (e) => e.status === 401 && e.message !== "Authentication disabled";
export const localMode = (e) => e.status === 401 && e.message === "Authentication disabled";
