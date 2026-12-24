import { cookies } from "next/headers";
import { Login } from "@/components/Login";
import { Workspace } from "@/components/Workspace";
import { COOKIE, passwordSet, validSession } from "@/lib/auth";

export default async function Page() {
  const session = (await cookies()).get(COOKIE)?.value;
  return validSession(session) ? <Workspace /> : <Login ready={passwordSet} />;
}
