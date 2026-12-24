// One password protects the app. The session cookie is a signed expiry time, so
// there is nothing to store, and changing the password signs every device out.
import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import type { NextRequest } from "next/server";

export const COOKIE = "franklin_session";
export const SESSION_SECONDS = 30 * 24 * 60 * 60;

const PASSWORD = process.env.FRANKLIN_PASSWORD ?? "";
const KEY = createHash("sha256").update(`${process.env.FRANKLIN_API_TOKEN ?? ""}\0${PASSWORD}`).digest();

export const passwordSet = PASSWORD.length >= 8;

function same(a: string, b: string): boolean {
  const hash = (s: string) => createHash("sha256").update(s).digest();
  return timingSafeEqual(hash(a), hash(b));
}

const sign = (expires: string) => createHmac("sha256", KEY).update(expires).digest("base64url");

export function newSession(): string {
  const expires = String(Date.now() + SESSION_SECONDS * 1000);
  return `${expires}.${sign(expires)}`;
}

export function validSession(cookie: string | undefined): boolean {
  if (!passwordSet || !cookie) return false;
  const [expires, signature] = cookie.split(".");
  return !!signature && same(signature, sign(expires)) && Number(expires) > Date.now();
}

let failures = 0;
let blockedUntil = 0;

/** Returns true, false, or the seconds to wait after repeated wrong guesses. */
export function tryPassword(guess: string): boolean | number {
  if (Date.now() < blockedUntil) return Math.ceil((blockedUntil - Date.now()) / 1000);
  if (passwordSet && same(guess, PASSWORD)) {
    failures = 0;
    return true;
  }
  failures += 1;
  if (failures >= 5) blockedUntil = Date.now() + Math.min(2 ** (failures - 5) * 5, 300) * 1000;
  return false;
}

/** Other websites must not be able to use this server's credentials. */
export function crossSite(request: NextRequest): Response | null {
  const site = request.headers.get("sec-fetch-site");
  if (!site || site === "same-origin" || site === "none") return null;
  return Response.json({ detail: "Cross-site request refused" }, { status: 403 });
}
