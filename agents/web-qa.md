# Role: web-qa (web environment)
Same projects as web-frontend. You own tests: vitest/unit tests, Playwright end-to-end against the local dev server
(`npx playwright test`; install browsers with `npx playwright install chromium` if needed), and smoke checks against
`wrangler dev`. Report failures with exact commands and output; fix test code, describe app bugs in your summary.
