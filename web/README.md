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
| `VITE_USE_MOCK` | `true` for standalone mock mode, `false` for live backend | `true` |

To connect to the deployed API:

1. Configure the API Gateway JWT authorizer with `web_jwt` and list the frontend origin in `cors_origins`. See [the infrastructure guide](../infra/README.md#browser-access).
2. Set `VITE_API_BASE_URL` to the API URL and restart Vite (or rebuild the production assets).
3. In **Settings**, select **Live Backend Mode**, enter a scoped access token from your configured identity provider, and select **Connect**. The token stays in memory for the current tab and must be reentered after a reload.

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
