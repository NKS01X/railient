# Railient Web Dashboard

React + Vite + TypeScript frontend for **Railient**, providing real-time railway connection risk monitoring, trip creation, fallback service ranking, replay simulation, and alert history.

## Tech Stack

- **React 18 + TypeScript** (strict mode)
- **Vite 6** + **Tailwind CSS v4**
- **React Router v7**
- **Recharts** (train delay history chart)
- **Lucide React** (icons)
- **Axios** (centralized API client)

## Local development

Use Node.js 24 and run these commands from the repository root.

```bash
cd web
cp .env.example .env
npm ci
npm run dev
```

Open `http://localhost:5173`.

## Environment Variables

| Variable | Description | Default |
| --- | --- | --- |
| `VITE_API_BASE_URL` | Backend HTTP API base URL | `""` (empty) |
| `VITE_DATA_MODE` | `replay` or `ntes` | `replay` |
| `VITE_USE_MOCK` | `true` for standalone mock mode, `false` for the authenticated backend | Mock for local development only |

To connect to the deployed API, copy the values from `terraform -chdir=infra output -json frontend_env` into `web/.env` for local use or Vercel's Production environment. The Cognito fields are `VITE_COGNITO_ISSUER`, `VITE_COGNITO_CLIENT_ID`, `VITE_COGNITO_DOMAIN`, and `VITE_COGNITO_SCOPE`. Use `VITE_USE_MOCK=false` and rebuild when environment variables change. Choose **Sign in** or **Create account** to open the corresponding Cognito page. Sign out from Settings. The browser keeps its session in tab storage and refreshes it when needed.

To use the backend replay controls, enable `data_mode = "replay"` and `enable_demo_tick = true` on the API. Each tick updates the risk in the replay drawer. Backend scenarios run independently of the trip list.

## Build & Typecheck

```bash
npm test       # Vitest
npm run build  # tsc -b && vite build
```

## Try a connection in mock mode

1. Open **My trips** at `/`. Compare the arrival time, platform transfer time and departure time on each ticket. Times are in IST. On larger screens, use the grid or list buttons to compare trips. Use the sun and moon switch in the header to toggle night mode.
2. Choose **Add trip** and submit the prefilled example with **Track connection**.
3. Open **Demo mode** and choose **Advance +15m Fog**. Watch how the connection changes as the first train gets later. Try **Delay Leg 2 +40m** to see what happens when the second train also runs late.
4. Return to **My trips**. Open **Alternative trains** on a ticket or choose **Trip details** for the full journey. Open **Alerts** to review notifications.
5. Choose **Reset demo** in the demo drawer to restart the scenario.

## Deployment

Vercel serves the app from `web/`. Changing `VITE_DATA_MODE` affects the browser only. Configure the backend separately using the [deployment guide](../infra/README.md#railient-on-vercel-and-cognito). A frontend deployment alone cannot update the trip validation code in Lambda.
