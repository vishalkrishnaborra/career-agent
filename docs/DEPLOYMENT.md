# Private HTTPS deployment

M9.1 selects **Tailscale Serve on the Personal plan**, the existing Next.js and FastAPI processes on the owner host, and the existing SQLite stores and scheduler on that host. Enrolled devices can use the authenticated dashboard and install the PWA at its HTTPS origin. Both application listeners bind to loopback. The managed layer supplies private networking and certificates. Cloud compute and cloud storage are deferred.

## Free-tier comparison

Reviewed official documentation on December 10, 2026. Recheck eligibility before activation.

| Option | Verified limits and decision |
| --- | --- |
| Tailscale Personal and Serve | Six users on one personal tailnet. Serve provides HTTPS for enrolled devices. Remote access depends on the owner host, FRIDAY, and Tailscale being up. Server work and storage use the existing host. [Personal plan](https://tailscale.com/docs/account/manage-plans/free-plans-discounts) · [Serve](https://tailscale.com/docs/features/tailscale-serve) |
| Render Free | Spins down after 15 idle minutes and takes about a minute to wake. 750 instance hours per workspace each month. Disk is ephemeral, persistent disks and cron require paid services, and free Postgres expires after 30 days. [Free instances](https://render.com/docs/free) |
| Cloudflare Workers, D1, and Cron Triggers | Workers Free allows 100,000 requests per day, 10 ms CPU per HTTP or cron invocation, and five cron triggers. D1 Free allows five million rows read and 100,000 rows written per day, with 500 MB per database and 5 GB per account. Queries can fail at free limits. This could support a bounded public catalogue adapter later. [Workers limits](https://developers.cloudflare.com/workers/platform/limits/) · [D1 pricing](https://developers.cloudflare.com/d1/platform/pricing/) · [D1 limits](https://developers.cloudflare.com/d1/platform/limits/) · [Cron](https://developers.cloudflare.com/workers/configuration/cron-triggers/) |
| Supabase Free and GitHub Actions schedules | Supabase Free has a 500 MB database and pauses inactive projects after a week. GitHub scheduled jobs can be delayed or dropped, and public repositories can lose scheduling after 60 days without activity. The current local database and scheduler avoid these dependencies. [Supabase pricing](https://supabase.com/pricing) · [GitHub schedule](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) |

Host sleep, loss of tailnet connectivity, expired enrollment, DNS, or certificate problems can interrupt remote access. On resumption, use the existing scheduler recovery and workflow audit trail. Reconcile uncertain application, mail, or calendar outcomes before retrying.

## Trust boundary

- **Cloud-compatible later** includes public catalogue refresh, normalization and deduplication, and aggregate health. Only approved public sources and public listing fields belong there. Personal fit ranking and approvals stay with the owner.
- **Owner host** retains local inference, browser automation, LaTeX, professional evidence, documents, credentials, Gmail and Calendar grants, and final dispatch. Existing cloud-model calls still require eligibility, consent, and the existing payload boundary.
- Require FRIDAY's Secure HttpOnly session in addition to tailnet enrollment. Restrict the selected node to the owner's devices and leave Funnel disabled. Tailscale identity headers do not grant dashboard privileges.

## Review and start on the owner host

1. **Owner setup** requires a Personal tailnet with the host and review device enrolled, access restricted to the owner, and MagicDNS and HTTPS enabled. Certificate transparency publishes the DNS name. Choose a neutral node name and review that disclosure. [HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates)
2. **Start with synthetic data.** Use the [private settings example](../deploy/private-settings.example). The backend requires an exact `https://machine.tailnet.ts.net` origin, required authentication, an existing absolute data directory, and an unset legacy `FRIDAY_PROFILE_TOKEN`. Store settings outside the repository with host-account access only. Existing encrypted API keys remain in their current vault. Generate one sign-in code using the existing local CLI and the selected data directory.
3. **Linux reference.** Build with `npm --prefix frontend ci` and `npm --prefix frontend run build`. The user-service manifests in `deploy/` assume `~/Resume_Agent`, `~/.venv`, and Node/npm in the user service PATH. Install the units with mode 0644 under `~/.config/systemd/user/` and put settings at `~/.config/friday/private.env` with mode 0600. Adjust checkout and interpreter paths for your host. Reload the user units and start `friday-frontend.service`. Keep one backend process per data directory. On Windows/WSL, use the existing Windows frontend and Debian backend commands with both ports bound to loopback and set the private deployment variables in Debian.
4. **Preflight.** Check `http://127.0.0.1:3000/api/health` and `/api/ready`. Readiness confirms that startup recovery completed. It makes no provider calls. Expect 401 on `/api/session` without a cookie. Verify both processes listen on loopback and inspect existing Serve and Funnel configuration for port conflicts.
5. **Owner activation after review.** Start `tailscale serve --bg --https=443 http://127.0.0.1:3000` on the frontend host. Confirm the URL matches `FRIDAY_DASHBOARD_ORIGIN` and is private to your tailnet. From an enrolled device, check readiness, sign in, test the PWA manifest and installation over HTTPS, and confirm a fresh browser remains signed out. OAuth enrollment still uses the owner-local callback.
6. **Local fallback.** Disable the dedicated Serve route with `tailscale serve --https=443 off`. Stop the private profile processes, unset `FRIDAY_DEPLOYMENT` and `FRIDAY_DASHBOARD_ORIGIN`, and restart the original local environment and data path. The loopback authentication mode stays opt-in and must never be proxied remotely.

## Cloud-to-local worker contract

M9.1 defines the contract. Existing queues stay authoritative. Worker enrollment and transport are deferred.

1. The enrolled device initiates outbound HTTPS to its allowlisted coordinator. Use a revocable per-device credential scoped to environment, owner, and capability. Dashboard cookies and profile tokens carry no worker privileges.
2. A versioned envelope includes a random task ID, capability enum, creation time, deadline, idempotency key, and optional opaque local reference. Initially allow only public catalogue refresh and coarse status across the cloud boundary. An opaque reference conveys no authority. Reject unknown capabilities, arbitrary commands or destinations, stale versions, and private blobs.
3. Claim atomically with an expiring lease and generation. Renew or complete only the current lease. On interruption, use bounded backoff with jitter and recover eligible read-only tasks before their deadline. Reconcile uncertain external dispatch locally before retry. A transport receipt conveys no workflow approval.
4. Sync allowlisted public records and redacted task state using stable operation IDs and an acknowledged versioned cursor. Deduplicate replay and keep private fields and approvals authoritative locally. Recheck approval, supervisor policy, and emergency stop when acting. Verify scope, replay, lease expiry, and revocation in M9.2 before exposing any worker endpoint.

## Migration, restore, and rollback

Remote access changes the dashboard origin while storage stays on the owner host. Before attaching existing data, stop writers and take a consistent local backup of the full data directory and any separate template store. Include SQLite sidecars, encrypted documents, and original key material. Protect the backup in a locally encrypted archive with restricted permissions.

Rehearse a restore to a separate private path under the original OS identity. Check SQLite integrity, encrypted professional evidence, document previews, template revisions, and linked applications. Preserve identifiers and verify integration configuration without printing keys or performing live calls. Windows DPAPI keys require their original Windows context. Moving to Linux or managed keys requires a reviewed export or re-encryption procedure. Keep dispatch and scheduling paused during review and keep the old environment available for rollback.
