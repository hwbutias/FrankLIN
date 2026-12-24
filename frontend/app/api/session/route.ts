import { NextResponse, type NextRequest } from "next/server";
import { COOKIE, crossSite, newSession, SESSION_SECONDS, tryPassword } from "@/lib/auth";

function respond(request: NextRequest, value: string, maxAge: number) {
  const response = new NextResponse(null, { status: 204 });
  // Tailscale and other HTTPS front ends set x-forwarded-proto; plain localhost does not.
  const secure = request.headers.get("x-forwarded-proto")?.split(",")[0].trim() === "https";
  response.cookies.set(COOKIE, value, { httpOnly: true, sameSite: "strict", secure, path: "/", maxAge });
  return response;
}

export async function POST(request: NextRequest) {
  const refused = crossSite(request);
  if (refused) return refused;
  const body = await request.json().catch(() => null);
  const result = tryPassword(typeof body?.password === "string" ? body.password : "");
  if (result === true) return respond(request, newSession(), SESSION_SECONDS);
  if (result === false) return Response.json({ detail: "That password is not right." }, { status: 401 });
  return Response.json({ detail: `Too many wrong tries. Wait ${result} seconds.` }, { status: 429 });
}

export async function DELETE(request: NextRequest) {
  return crossSite(request) ?? respond(request, "", 0);
}
