---
paths:
  - "src/**/*"
  - "scripts/**/*"
---

A flag or timestamp on shared state needs three answers written down where it is declared: who sets it, who clears it, and what a second concurrent caller does. Give each a test for the concurrent case.

**State that others change too** (a config file, a system setting, a process): check it again right before acting, and act only on a clear yes. "Can't tell" is never "gone" or "free". For work in several steps, say what is left if it stops between any two, and test an interruption at each.

A timer, callback or late reply that can outlive the request or connection it was made for must check it still belongs to the current one (a generation counter or an identity check) before it acts. Test it by letting the old one fire after a new one has started.

Validate inputs at boundaries. Enforce authorization on the server, never just in the UI. Use parameterized queries or the ORM, never string-built SQL. Handle errors explicitly and return useful messages without leaking internals. Keep secrets in env vars and out of logs. Where output is masked, test a secret that is escaped, split over lines or reads, cut by a trim, and overlapping another.
