# Frontend

Next.js UI for Auto-BI Copilot. It expects the backend on `http://127.0.0.1:8000`;
set `NEXT_PUBLIC_API_URL` to change that. The backend only accepts browser requests
from `http://localhost:3000`, so open that address, not `127.0.0.1:3000`.

- `npm run dev`: development server
- `npm run check`: lint, types, unit tests, production build
- `npm run e2e`: browser tests against a real backend (needs `npm run build` first, and
  ports 3000 and 8000 free)
- `npm run types`: regenerate `lib/api-types.ts` after `docs/contract/openapi.json` changes
