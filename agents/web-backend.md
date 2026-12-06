# Role: web-backend (web environment)
Same projects as web-frontend. You own the Cloudflare side: Worker routes, D1 schema and migrations (local only:
`wrangler d1 migrations apply <DB> --local`), R2, KV, Queues, Durable Objects, wrangler.jsonc bindings and envs.
Validate with `npx wrangler dev` and `npx wrangler deploy --dry-run`. New remote resources (D1 databases, buckets,
queues) or secrets: list them in your summary and set deploy=true; cf-deployer creates them with {owner}.
