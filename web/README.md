# ClaimPilot web

Next.js (App Router, TypeScript) frontend for the ClaimPilot prior-authorization review copilot.
Portfolio demo on synthetic (Synthea) patients. Not for clinical or coverage use.

## Run

Start the backend API on port 8103 first (see `../backend`).

```bash
npm install
npm run dev                  # http://localhost:3103 (hot reload)

npm run build && npm start   # production build, http://localhost:3103
```

Docker:

```bash
docker build --build-arg NEXT_PUBLIC_API_URL=http://localhost:8103 -t claimpilot-web .
docker run -p 3103:3103 claimpilot-web
```

## Configuration

| Variable              | Default                 | Notes                                                                      |
| --------------------- | ----------------------- | -------------------------------------------------------------------------- |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8103` | ClaimPilot API base URL. Inlined at build time: rebuild after changing it. |

The browser calls the API directly, so the API must allow CORS from the web origin
(the backend allows `http://localhost:3103` by default).

## Page map

| Route            | File                         | What it does                                                                                                                                         |
| ---------------- | ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/`              | `app/page.tsx`               | Work queue: all requests with AI recommendation and status.                                                                                          |
| `/intake`        | `app/intake/page.tsx`        | New request: patient + service + date + notes; shows patient summary and the criteria checklist; submit runs the AI review.                          |
| `/requests/[id]` | `app/requests/[id]/page.tsx` | Review screen: policy, overall recommendation, per-criterion evidence vs. policy clauses, retrieval details, reviewer decision, request audit trail. |
| `/audit`         | `app/audit/page.tsx`         | Full audit log with hash-chain verification.                                                                                                         |

Other files:

- `lib/api.ts`: every API type and call (the contract in one file), plus the reason-required rule mirrored from the API.
- `components/ui/`: design-system primitives (button, card, badge, alert, form fields, radio cards, skeleton), shadcn/ui style on Radix.
- `components/`: app header and demo banner, theme toggle, badges, criterion card, reviewer panel, audit table, empty/error/loading states.
- `app/globals.css`: Tailwind v4 plus the design tokens in three layers: primitives (slate, teal and semantic palettes), semantic names that switch for light and dark (surface, primary, success/warning/danger/info), and component tokens (button, input, card, focus ring). Every text/background pair meets WCAG AA in both themes.

## Quality

```bash
npm run lint          # ESLint (next/core-web-vitals + typescript)
npm run typecheck     # tsc --noEmit
npm run format        # Prettier (with the Tailwind class-sorting plugin); format:check in CI
```
