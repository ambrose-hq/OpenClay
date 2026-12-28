export default async function api(path, body, method = body ? "POST" : "GET") {
  const res = await fetch("/api" + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (res.status === 204) return;
  const data = await res.json().catch(() => null);
  if (res.status === 401 && data?.detail === "Invalid or expired token")
    window.location.replace("/sign-in");
  if (!res.ok)
    throw new Error(
      Array.isArray(data?.detail)
        ? data.detail.map((x) => x.msg).join(", ")
        : data?.detail || "Request failed (" + res.status + ")",
    );
  return data;
}

/** Whether this person may not do what only a workspace owner can. */
export async function isMember() {
  // Fails when the app runs without sign-in. Then everyone can do everything.
  const me = await api("/v1/me").catch(() => null);
  return !!me && me.role !== "owner";
}
