# Web console

Next.js (App Router) client for the console API. Screens follow SPEC.md sections 9 and 15.8.

```
npm install
npm run dev        # http://localhost:3000
npm run build      # production build and type check
```

`NEXT_PUBLIC_API_URL` sets the API address (default `http://localhost:8000`). Sign-in is the development sign-in of
the API (`AUTH_MODE=mock`): the chosen email is kept in localStorage and sent as `Bearer dev:<email>`.

The navigation comes from `GET /v1/me/access`: items are hidden, shown as "Enable in project", "Request access" or
"Later phase" by the access state. A page URL typed directly gets the same message.
