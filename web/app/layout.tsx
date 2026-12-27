// Root layout: wraps every route. A Server Component; the header and theme switch are client components.
import type { Metadata, Viewport } from "next";
import "./globals.css";
import { AppHeader } from "@/components/AppHeader";
import { themeInitScript } from "@/components/ThemeToggle";
import { AuthGate, SessionProvider } from "@/lib/session";

export const metadata: Metadata = {
  title: { default: "ClaimPilot — prior-auth review copilot", template: "%s · ClaimPilot" },
  description:
    "Portfolio demo: AI-assisted prior-authorization review with policy citations. Synthetic patients, not for clinical use.",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#0f172a" },
  ],
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        {/* Sets the dark class before first paint, so the page never flashes the wrong theme. */}
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
      </head>
      <body className="min-h-dvh">
        <a
          href="#main"
          className="focus:bg-surface sr-only focus:not-sr-only focus:fixed focus:top-4 focus:left-4 focus:z-50 focus:rounded-md focus:px-4 focus:py-2 focus:shadow"
        >
          Skip to content
        </a>
        <SessionProvider>
          <AppHeader />
          <main id="main" className="mx-auto max-w-7xl px-4 py-8 sm:px-6">
            <AuthGate>{children}</AuthGate>
          </main>
        </SessionProvider>
        <footer className="text-muted-foreground mx-auto max-w-7xl px-4 pb-8 text-xs sm:px-6">
          ClaimPilot is a portfolio demo. Policies: CMS National Coverage Determinations. Patients: Synthea synthetic
          records.
        </footer>
      </body>
    </html>
  );
}
