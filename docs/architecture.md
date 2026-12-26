# Architecture

Status: not initialized. Filled by /callista:bootstrap-project.

## Preferred default stack

<!-- Optional. Fill this in once and keep it across projects so bootstrap reuses it.
Example: Next.js (App Router) + TypeScript + Tailwind + shadcn/ui, Postgres via Supabase, Vitest + Playwright, deployed on Vercel. -->

## Stack

## Structure

Main folders and what lives where.

## Data flow

How a request or user action moves through the system.

## Gotchas

Framework or library behaviour that surprised us. Read before UI or framework work. One line each, with the fix.
<!-- e.g. "Next 16 + Cache Components: synchronous DB reads are prerendered into static HTML unless the page awaits connection()." -->

## Assumptions

True today, will break later. /callista:handoff raises these when the next step crosses one.
<!-- e.g. "'Today' is the server's local date: fine locally, wrong on a UTC server. Breaks at: deploy." -->

- An app on 127.0.0.1 and Tailscale Serve can share a port number. Unverified; check first in milestone 1.
- The tailnet's access rules admit only people the user trusts. Breaks at: sharing the tailnet or this machine.
- `/usr/local/bin/python3` stays at 3.11 or newer. Breaks at: a Python change or removal.
- Agents can run `preview` outside their sandbox. Unverified for Codex; check in milestone 5.

## Decisions

One line each: date, decision, why. Only decisions worth remembering.
