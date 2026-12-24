// Forwards browser calls to the FrankLIN API, adding the token server-side so
// it never reaches the browser.
import type { NextRequest } from "next/server";

export const dynamic = "force-dynamic";

const API = process.env.FRANKLIN_API_URL ?? "http://127.0.0.1:8000";
const TOKEN = process.env.FRANKLIN_API_TOKEN ?? "";

async function forward(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  // This proxy holds the credential, so other websites must not be able to use it.
  const site = request.headers.get("sec-fetch-site");
  if (site && site !== "same-origin" && site !== "none") {
    return Response.json({ detail: "Cross-site request refused" }, { status: 403 });
  }
  const { path } = await params;
  const headers = new Headers();
  const type = request.headers.get("content-type");
  if (type) headers.set("content-type", type);
  if (TOKEN) headers.set("authorization", `Bearer ${TOKEN}`);

  const init: RequestInit & { duplex?: "half" } = { method: request.method, headers, signal: request.signal };
  if (request.body) {
    init.body = request.body;
    init.duplex = "half";
  }
  let upstream: Response;
  try {
    upstream = await fetch(`${API}/${path.map(encodeURIComponent).join("/")}`, init);
  } catch {
    return Response.json({ detail: "The FrankLIN API is not running." }, { status: 502 });
  }
  const out = new Headers({ "cache-control": "no-store" });
  for (const name of ["content-type", "content-disposition", "x-content-type-options"]) {
    const value = upstream.headers.get(name);
    if (value) out.set(name, value);
  }
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export { forward as GET, forward as POST, forward as PATCH, forward as DELETE };
