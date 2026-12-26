"use client"; // usePathname() reads the browser URL, so this runs on the client.

import { ClipboardList, FilePlus2, Menu, ScrollText, UserRound, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { CAN, DEMO_USERS, setCurrentUser, useCurrentUser } from "@/lib/identity";
import { cn } from "@/lib/utils";
import { LogoMark } from "./LogoMark";
import { ThemeToggle } from "./ThemeToggle";

const LINKS = [
  { href: "/", label: "Work queue", icon: ClipboardList },
  { href: "/intake", label: "New request", icon: FilePlus2 },
  { href: "/audit", label: "Audit log", icon: ScrollText },
];

export function AppHeader() {
  const path = usePathname();
  const [open, setOpen] = useState(false);
  const user = useCurrentUser();
  const visible = LINKS.filter((l) => l.href !== "/intake" || CAN.submit(user.role));

  // "/requests/7" belongs to the queue section.
  const isActive = (href: string) =>
    href === "/" ? path === "/" || path.startsWith("/requests") : path.startsWith(href);

  const links = (mobile: boolean) =>
    visible.map(({ href, label, icon: Icon }) => (
      <li key={href}>
        <Link
          href={href}
          aria-current={isActive(href) ? "page" : undefined}
          onClick={() => setOpen(false)} // close the mobile menu after navigating
          className={cn(
            "flex items-center gap-2 rounded-md px-3 text-sm font-medium transition-colors",
            mobile ? "h-11" : "h-9",
            isActive(href)
              ? "bg-primary-soft text-primary-soft-foreground"
              : "text-muted-foreground hover:bg-surface-muted hover:text-foreground",
          )}
        >
          <Icon className="size-4" aria-hidden="true" />
          {label}
        </Link>
      </li>
    ));

  return (
    <header className="border-border bg-surface/90 supports-[backdrop-filter]:bg-surface/75 sticky top-0 z-30 border-b backdrop-blur">
      <DemoBanner />
      <div className="mx-auto flex h-16 max-w-7xl items-center gap-4 px-4 sm:px-6">
        <Link href="/" className="flex items-center gap-2 rounded-md" aria-label="ClaimPilot home">
          <LogoMark />
          <span className="flex flex-col leading-tight">
            <span className="text-base font-semibold tracking-tight">ClaimPilot</span>
            <span className="text-muted-foreground hidden text-xs sm:block">Prior-auth review copilot</span>
          </span>
        </Link>
        <nav aria-label="Main" className="ml-4 hidden md:block">
          <ul className="flex items-center gap-1">{links(false)}</ul>
        </nav>
        <div className="ml-auto flex items-center gap-1">
          <UserSwitcher current={user.name} />
          <ThemeToggle />
          <button
            type="button"
            className="hover:bg-surface-muted inline-flex size-10 items-center justify-center rounded-md md:hidden"
            aria-expanded={open}
            aria-controls="mobile-nav"
            aria-label={open ? "Close menu" : "Open menu"}
            onClick={() => setOpen((o) => !o)}
          >
            {open ? <X className="size-5" /> : <Menu className="size-5" />}
          </button>
        </div>
      </div>
      {open && (
        <nav id="mobile-nav" aria-label="Main" className="border-border border-t px-4 py-2 md:hidden">
          <ul className="flex flex-col gap-1">{links(true)}</ul>
        </nav>
      )}
    </header>
  );
}

/** Demo sign-in: pick who you are. Each role sees and may do different things (see lib/identity.ts). */
function UserSwitcher({ current }: { current: string }) {
  return (
    <label className="border-border bg-surface hover:border-input-border-hover flex h-9 items-center gap-2 rounded-md border px-2 text-sm">
      <UserRound className="text-muted-foreground size-4 shrink-0" aria-hidden="true" />
      <span className="sr-only">Signed in as (demo user)</span>
      <select
        value={current}
        onChange={(e) => setCurrentUser(e.target.value)}
        className="max-w-36 cursor-pointer bg-transparent font-medium outline-none sm:max-w-none"
      >
        {DEMO_USERS.map((u) => (
          <option key={u.name} value={u.name}>
            {u.name} · {u.title}
          </option>
        ))}
      </select>
    </label>
  );
}

/** Always visible (it sits inside the sticky header): this is a demo, not a clinical tool. */
function DemoBanner() {
  return (
    <div role="note" className="border-warning-border bg-warning-soft text-warning border-b">
      <p className="mx-auto max-w-7xl px-4 py-1.5 text-xs font-medium sm:px-6 sm:py-2 sm:text-sm">
        <strong>Demo, not for clinical use.</strong> <span className="sm:hidden">Synthetic patients only.</span>
        <span className="hidden sm:inline">
          Synthetic patients (Synthea) only. Not for coverage decisions. A human reviewer makes every final decision.
        </span>
      </p>
    </div>
  );
}
