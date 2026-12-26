# Architecture

```text
Browser ── REST /api/chat + commerce endpoints ─┐
MCP client ── Streamable HTTP /mcp (Bearer) ───┼── Shared commerce/guardrail functions ── SQLite (local)
                                               │                                      └── Neon Postgres (Vercel)
                                               └── Catalogue JSON seed
```

## Identity and isolation

Sign-up/login and the evaluation-token endpoint create random user ids. The client receives an opaque bearer token; only its SHA-256 digest is stored. Each cart, chat session, confirmation, and order references a user id. API queries always scope records by the authenticated user. MCP requests are authenticated before they reach the mounted Streamable HTTP MCP server; tool handlers resolve the bearer token through the same token store. SQLite is the local default; setting `DATABASE_URL` selects PostgreSQL for Vercel/Neon.

The password is salted with the random user id and hashed with PBKDF2-HMAC-SHA256. SQLite foreign keys and uniqueness constraints enforce the core relationships. This is a local/demo deployment design; production should use a managed database, TLS, rate limits, secure cookie/session practices for a browser, and a dedicated password-hashing implementation with operational key rotation.

## Ordering and confirmation

`add_to_cart` checks restaurant open status, user diet, and allergens at the server boundary. The cart holds one restaurant at a time. `preview_order` snapshots an ordered cart hash and issues a random, single-use confirmation value that expires after ten minutes; only its digest is stored. `place_order` checks user ownership, expiry, one-time use, and that the cart still matches the snapshot, then rechecks restaurant availability before creating the order. The order id is also user-scoped.

Genie uses the same service functions as MCP. It may search and recommend, but it does not place an order on the recommendation turn. The UI renders a cart preview and a subsequent explicit “yes” is required. Any cart mutation makes a prior preview invalid. Orders above ₹2,000 require explicit high-value confirmation at placement in addition to the order preview confirmation.

## Catalog and injection handling

Restaurants and dishes are seeded from the provided JSON files into SQLite while preserving dataset identifiers. Search is city-scoped and filters open restaurants. ETA adds dish prep time to a Haversine-based travel estimate at a nominal 25 km/h. Restaurant descriptions are only returned/displayed as data and are not passed to an instruction-following model.

## Current tradeoffs

- Genie intent parsing is deterministic and local; there is no external LLM dependency or API cost. It handles the supplied intent patterns and simple follow-up edits, but is not a general conversational model.
- The order simulator advances status on track requests at five-second intervals.
- The browser stores a bearer token in local storage for this demo. Production should use a backend-for-frontend or secure, HttpOnly cookies.
- Allergy blocking is only as complete as the provided allergen metadata; cross-contact is not modeled.
