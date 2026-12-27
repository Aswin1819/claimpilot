"use client";
// Who is signed in. <SessionProvider> wraps the app; <AuthGate> around the page content shows a
// sign-in screen instead of the page when there is no valid access token. The API is the judge
// of the token (GET /api/me), so an expired or forged one also lands on the sign-in screen.
import { LogIn, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { api, ApiError, SIGNED_OUT_EVENT, type Me } from "./api";
import { getAccessToken, login } from "./oidc";

type Session = { status: "loading" | "signed-out" | "signed-in"; me: Me | null; error: string | null };

const SessionContext = createContext<Session>({ status: "loading", me: null, error: null });

export function useSession(): Session {
  return useContext(SessionContext);
}

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [session, setSession] = useState<Session>({ status: "loading", me: null, error: null });

  const refresh = useCallback(() => {
    // No token: signed out without asking the API (its 401 would fire the signed-out event again).
    const check = getAccessToken() ? api.me() : Promise.reject(new ApiError(401, "signed out"));
    check
      .then((me) => setSession({ status: "signed-in", me, error: null }))
      .catch((e: Error) =>
        setSession({
          status: "signed-out",
          me: null,
          // A 401 is just "sign in again"; anything else (API down, no role) is worth showing.
          error: e instanceof ApiError && e.status === 401 ? null : e.message,
        }),
      );
  }, []);

  useEffect(() => {
    if (pathname === "/callback") return; // the callback page finishes sign-in, then navigates
    refresh();
    window.addEventListener(SIGNED_OUT_EVENT, refresh);
    return () => window.removeEventListener(SIGNED_OUT_EVENT, refresh);
  }, [pathname, refresh]);

  return <SessionContext.Provider value={session}>{children}</SessionContext.Provider>;
}

export function AuthGate({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const session = useSession();
  if (pathname === "/callback") return <>{children}</>;
  if (session.status !== "signed-in") return <SignInScreen session={session} />;
  // The administrator runs the system without seeing patients: only the policy page is theirs.
  if (session.me?.role === "admin" && pathname !== "/admin") return <AdminOnly />;
  return <>{children}</>;
}

function SignInScreen({ session }: { session: Session }) {
  const [error, setError] = useState<string | null>(null);
  if (session.status === "loading") {
    return <p className="text-muted-foreground text-sm">Checking your sign-in…</p>;
  }
  return (
    <Card className="mx-auto mt-12 max-w-md p-8 text-center">
      <h1 className="text-2xl font-semibold">Sign in to ClaimPilot</h1>
      <p className="text-muted-foreground mt-2 text-sm">
        Prior-auth requests hold patient records, so every page needs a signed-in user. Your role decides what you can
        see and decide, and every view is written to the audit log under your name.
      </p>
      {(session.error || error) && (
        <p role="alert" className="text-danger mt-4 text-sm">
          {session.error || error}
        </p>
      )}
      <Button
        className="mt-6 w-full"
        onClick={() => login().catch((e: Error) => setError(`Cannot reach the sign-in service: ${e.message}`))}
      >
        <LogIn className="size-4" aria-hidden="true" />
        Sign in
      </Button>
    </Card>
  );
}

function AdminOnly() {
  return (
    <Card className="mx-auto mt-12 max-w-md p-8 text-center">
      <ShieldCheck className="text-muted-foreground mx-auto mb-2 size-8" aria-hidden="true" />
      <h1 className="text-xl font-semibold">Administrators do not see patient data</h1>
      <p className="text-muted-foreground mt-2 text-sm">
        Your role loads new payer policy editions. Requests, patients and the audit log are for the care team and
        compliance.
      </p>
      <Button asChild className="mt-6 w-full">
        <Link href="/admin">Open policy editions</Link>
      </Button>
    </Card>
  );
}
