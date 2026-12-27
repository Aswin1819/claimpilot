"use client";
// Who is signed in, and what each role may do. The user and role come from the access token
// (lib/oidc.ts, checked by the API in backend/claimpilot/auth.py); the API enforces every rule
// below, the screen only hides what would be refused anyway.
import { useSession } from "./session";

export type Role = "intake" | "nurse" | "physician" | "compliance" | "admin";

export const ROLE_TITLE: Record<Role, string> = {
  intake: "Intake coordinator",
  nurse: "Nurse reviewer",
  physician: "Medical director",
  compliance: "Compliance officer",
  admin: "Administrator",
};

export interface SignedInUser {
  id: string; // username at the identity provider; what the audit log records
  name: string;
  role: Role;
  title: string;
}

/** What each role may do; mirrors the checks in backend/claimpilot/api.py. */
export const CAN = {
  submit: (r: Role) => r === "intake" || r === "nurse" || r === "physician",
  decide: (r: Role) => r === "nurse" || r === "physician",
  deny: (r: Role) => r === "physician",
  rerun: (r: Role) => r === "nurse" || r === "physician",
  readPatients: (r: Role) => r !== "admin",
  readRequestAudit: (r: Role) => r === "nurse" || r === "physician" || r === "compliance",
  readFullAudit: (r: Role) => r === "compliance",
  managePolicies: (r: Role) => r === "admin",
};

const NOBODY: SignedInUser = { id: "", name: "", role: "compliance", title: "" };

/** The signed-in user. Pages render inside <AuthGate>, so this is a real user there. */
export function useCurrentUser(): SignedInUser {
  const { me } = useSession();
  if (!me) return NOBODY;
  return { ...me, title: ROLE_TITLE[me.role] ?? me.role };
}
