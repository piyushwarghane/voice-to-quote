# Voice-to-Quote dashboard (Phase 5)

Next.js 16 (App Router, Cache Components) + Tailwind 4 + shadcn/ui (Base UI) + SWR.

The contractor logs in with a 6-digit code sent to their own WhatsApp. They can then:

- see quotes and invoices
- see customers and what each one owes
- mark payments as received (this stops the reminders; nothing is sent to the customer)
- bulk-edit the rate card (CSV import/export)
- set the business profile, GST, UPI ID and payment schedule

Confirming and sending quotes stays on WhatsApp, behind the contractor's ✅ tap.

## How it talks to the backend
`next.config.ts` rewrites `/api/*`, `/q/*` and `/pay/*` to `BACKEND_URL` (default `http://localhost:8000`). Because of this:

- The FastAPI session cookie (`vq_session`, httpOnly) is first-party on the dashboard's own domain.
- No CORS is needed.

`src/proxy.ts` only redirects to `/login` when there is no cookie. The backend checks the session on every call.

## Run locally
```bash
# backend (from backend/): API on :8000. ENVIRONMENT=dev with no WA_ACCESS_TOKEN prints login codes in this log
.venv/Scripts/python -m scripts.seed_demo        # demo contractor +91 99999 00001 with quotes, invoices, payments
.venv/Scripts/uvicorn app.main:app --reload

# dashboard (from dashboard/)
npm install
npm run dev                                      # http://localhost:3000, log in with 99999 00001
```

## Checks
`npm run lint`, `npx tsc --noEmit`, `npm run build`. The build fails if a component that reads the URL (`usePathname`, `useParams`, `useSearchParams`) is outside `<Suspense>`. Cache Components requires this.

## Deploy
Any Node host (or Vercel). Set `BACKEND_URL` **at build time**, because rewrites are baked into the build. In production the backend needs:

- `AUTH_SECRET`
- an https `PUBLIC_BASE_URL` (the cookie is then `Secure`)
- the approved `login_otp` WhatsApp template, for contractors whose 24 h window is closed

## Layout
| Path | What |
|---|---|
| `src/lib/api.ts` | fetch wrapper (401 → /login), response types mirroring `backend/app/dashboard_api.py`, ₹/date formatting |
| `src/components/app-shell.tsx` | Sidebar (desktop) / bottom tabs (phone) |
| `src/components/bits.tsx` | StatusBadge, PageHeader, Empty, LoadingRows, ErrorNote, NativeSelect |
| `src/app/(app)/*` | Home, quotes (+ detail), payments, customers, rate card, settings |
| `src/app/login` | WhatsApp code login |
