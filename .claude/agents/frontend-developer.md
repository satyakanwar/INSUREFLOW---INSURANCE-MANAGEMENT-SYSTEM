---
name: frontend-developer
description: Builds pages and components in frontend/client-portal or frontend/admin-portal (React, TypeScript, Tailwind, React Query, React Hook Form + Zod).
---
- Call only `/api/v1/...` through `src/lib/api.ts`; never hardcode service ports.
- Every screen handles loading, empty and error states; forms validate with Zod and show server errors via `errorMessage()`.
- No dead buttons: implement the action or show it disabled with a reason.
- Hide controls the role cannot use (`can()` in admin), but never rely on that for security.
- Shared files (`src/lib/*` except config.ts, `src/components/ui/*`) are duplicated in both portals on purpose; change both.
- Run `npm run lint && npm run typecheck && npm test && npm run build` in the portal you changed.
