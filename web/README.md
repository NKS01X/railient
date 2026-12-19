# Fog Mode Web Dashboard

React + Vite + TypeScript frontend for **Fog Mode**, providing real-time railway connection risk monitoring, trip creation, fallback service ranking, replay simulation, and alert history.

## Tech Stack

- **React 18 + TypeScript** (strict mode)
- **Vite 6** + **Tailwind CSS v4**
- **React Router v7**
- **Recharts** (train delay history chart)
- **Lucide React** (icons)
- **Axios** (centralized API client)

## Setup & Local Development

```bash
cd web
cp .env.example .env
npm install
npm run dev
```

Open `http://localhost:5173`.

## Environment Variables

| Variable | Description | Default |
| --- | --- | --- |
| `VITE_API_BASE_URL` | Backend HTTP API base URL | `""` (empty) |
| `VITE_DATA_MODE` | `replay` or `ntes` | `replay` |
| `VITE_USE_MOCK` | `true` for standalone mock mode, `false` for the authenticated backend | Mock for local development only |

To connect to the deployed API, copy the values from `terraform -chdir=infra output -json frontend_env` into `web/.env` for local use or Vercel's Production environment. The Cognito fields are `VITE_COGNITO_ISSUER`, `VITE_COGNITO_CLIENT_ID`, `VITE_COGNITO_DOMAIN`, and `VITE_COGNITO_SCOPE`. Use `VITE_USE_MOCK=false` and rebuild when environment variables change. Start on the app's sign-in screen and use Cognito's signup link to create an account. Sign out from Settings. The browser keeps its session in tab storage and refreshes it when needed.

To use the backend replay controls, enable `data_mode = "replay"` and `enable_demo_tick = true` on the API. Each tick updates the risk in the replay drawer. Backend scenarios run independently of the trip list.

## Build & Typecheck

```bash
npm run lint   # tsc --noEmit
npm run build  # tsc -b && vite build
```

## Demo Walkthrough

1. Open the **Dashboard** (`/`) to see overview metrics, active trips, and the live connection monitor.
2. Click **Create Trip** (`/trips/new`) to configure a two-leg journey on the `NDLS–CNB–LKO–BSB` corridor.
3. Open **Replay Simulator** from the sidebar or top navbar (`DATA_MODE=replay`) to test:
   - **Advance +15m Fog** (`SAFE` → `WATCH` → `AT_RISK` → `MISSED`)
   - **Drop Next 3 Pings** (`STALE` data trust + `STALE_DATA` alert)
   - **Change to Distant Platform** (updated transfer buffer `tau`)
   - **Delay Leg 2 +40m** (extended transfer window / recovery)
4. Inspect **Top 3 Fallback Services** and deduplicated **Alert History** (`/alerts`).
