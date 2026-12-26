import { useSyncExternalStore } from "react";

// Demo identity: who is using the app and in which role. The API reads it from two headers.
// This is NOT authentication (anyone can pick any user). In production the same two values come
// from single sign-on; the role rules on the server stay the same.

export type Role = "intake" | "nurse" | "physician" | "compliance";

export interface DemoUser {
  name: string;
  role: Role;
  title: string; // what the person does, shown in the picker
}

export const DEMO_USERS: DemoUser[] = [
  { name: "Maya Chen", role: "intake", title: "Intake coordinator" },
  { name: "J. Rivera, RN", role: "nurse", title: "Nurse reviewer" },
  { name: "Dr. A. Okafor", role: "physician", title: "Medical director" },
  { name: "S. Patel", role: "compliance", title: "Compliance officer" },
];

/** What each role may do; mirrors the checks in backend/claimpilot/api.py. */
export const CAN = {
  submit: (r: Role) => r === "intake" || r === "nurse" || r === "physician",
  decide: (r: Role) => r === "nurse" || r === "physician",
  deny: (r: Role) => r === "physician",
  rerun: (r: Role) => r === "nurse" || r === "physician",
  readRequestAudit: (r: Role) => r !== "intake",
  readFullAudit: (r: Role) => r === "compliance",
};

const KEY = "claimpilot.user";
const DEFAULT = DEMO_USERS[1]; // most visits are a nurse working the queue

export function currentUser(): DemoUser {
  if (typeof window === "undefined") return DEFAULT;
  const name = window.localStorage.getItem(KEY);
  return DEMO_USERS.find((u) => u.name === name) ?? DEFAULT;
}

export function setCurrentUser(name: string) {
  window.localStorage.setItem(KEY, name);
  // Every page loads its data for the signed-in user, so a full reload is the simplest correct refresh.
  window.location.reload();
}

const noop = () => () => {};

/** The signed-in demo user, hydration-safe (the server render uses the default user). */
export function useCurrentUser(): DemoUser {
  const name = useSyncExternalStore(
    noop, // the user only changes through setCurrentUser, which reloads the page
    () => currentUser().name,
    () => DEFAULT.name,
  );
  return DEMO_USERS.find((u) => u.name === name) ?? DEFAULT;
}

export function identityHeaders(): Record<string, string> {
  const u = currentUser();
  return { "X-ClaimPilot-User": u.name, "X-ClaimPilot-Role": u.role };
}
