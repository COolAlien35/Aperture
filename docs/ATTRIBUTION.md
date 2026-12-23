# Contributor and release review · 19 December 2026

Review covers [fa6c8f6](https://github.com/COolAlien35/Aperture/commit/fa6c8f6e5aea2fd160bcbe67cf3f2369e312dc93) and the four [branch tips](RELEASE_EVIDENCE.md#branch-and-attribution-review). The examples below identify authorship in Git and associated GitHub accounts. The team designated `COolAlien35` to confirm credit and project license terms. Both decisions remain pending.

## Pulkit Pandey

GitHub associates the [Pulkit Pandey license change](https://github.com/COolAlien35/Aperture/commit/1a34263) and [COolAlien35 gateway implementation](https://github.com/COolAlien35/Aperture/commit/01638a4) with the same COolAlien35 account.

| Work | Implementation | Review |
|---|---|---|
| Initial gateway | [Repository scaffold](https://github.com/COolAlien35/Aperture/commit/5cbddce), [translation, streaming and fallback](https://github.com/COolAlien35/Aperture/commit/01638a4), [edge cases](https://github.com/COolAlien35/Aperture/commit/4ecae70) | Original baseline history |
| Settlement delivery | [Indexed relay](https://github.com/COolAlien35/Aperture/commit/dbcf211) | [PR 34](https://github.com/COolAlien35/Aperture/pull/34) |
| Event quarantine | [Poison record handling](https://github.com/COolAlien35/Aperture/commit/797ef84) | [PR 37](https://github.com/COolAlien35/Aperture/pull/37) |
| Dashboard verification | [Browser status and proxy startup](https://github.com/COolAlien35/Aperture/commit/4242c94) | [PR 41](https://github.com/COolAlien35/Aperture/pull/41) |
| Semantic cache | [Glossary indexing and evaluation](https://github.com/COolAlien35/Aperture/commit/af9823a) | [PR 43](https://github.com/COolAlien35/Aperture/pull/43) |

Pulkit also merged [the baseline PR](https://github.com/COolAlien35/Aperture/pull/1) and [the P11 closeout](https://github.com/COolAlien35/Aperture/pull/44). Merge credit is separate from the work by other authors below.

## Team contributions

- **xerlixx** contributed [authentication and budget integration](https://github.com/COolAlien35/Aperture/commit/78fe64d), [stream reconciliation](https://github.com/COolAlien35/Aperture/commit/edb7cd4), [governance and forecasting](https://github.com/COolAlien35/Aperture/commit/e42f29c) and [additional governance tests](https://github.com/COolAlien35/Aperture/commit/9b3fe02).
- **Soham Banerjee (oki-dokii)** contributed [schema initialization](https://github.com/COolAlien35/Aperture/commit/5ed42bf) and [Kafka provisioning](https://github.com/COolAlien35/Aperture/commit/c4089aa). Later work includes [tracing](https://github.com/COolAlien35/Aperture/commit/d125384), [staging infrastructure](https://github.com/COolAlien35/Aperture/commit/e59cb80), [benchmark timing](https://github.com/COolAlien35/Aperture/commit/f4d3cfc) and [incident rehearsals](https://github.com/COolAlien35/Aperture/commit/43ece25).
- The separate Team C branch includes [consumer](https://github.com/COolAlien35/Aperture/commit/a1f2f01) and [dashboard](https://github.com/COolAlien35/Aperture/commit/937e0dc) work by Soham. Its seven unique commits remain outside the reviewed ancestry. See the [consumer comparison](adr/002-consumer-projection.md). The repository PR search found no original team-head PRs. Confirm any alternate links during team review.

## Distribution review

The project [LICENSE](../LICENSE) was blank at the time of this review, after the original MIT terms were removed. Record the contributors' approval before adopting a project license. The [dependency inventory](DEPENDENCIES.md) records 48 Python pins and 49 dashboard runtime entries, with upstream notices for five direct dashboard packages. Recheck the final artifact and its SBOM for additional notices. Verify ownership or permission for the two legacy PNG diagrams and review any imported dashboard assets before redistribution.

## Release summary for review

The reviewed tree supports bounded text chat, tenant budgets, settlement replay and a dashboard. [Known limits](API.md) include unsupported tools and multimodal requests. [Benchmark evidence](PERFORMANCE.md) shows 268.205 ms JSON gateway p95 and 22.22% cache reduction. Both missed target. AWS throughput, spend and live restore remain unverified.

[Hosted CI](https://github.com/COolAlien35/Aperture/actions/runs/50455665946) passed at fa6c8f6. The dashboard-browser-results artifact contained only the [SDK settlement log](evidence/p18/fa6c8f6/sdk.txt) and [three passing browser checks](evidence/p18/fa6c8f6/browser.txt). These copies preserve the original bytes with text extensions. Verify them with `shasum -a 256 -c SHA256SUMS` in their directory. No demo keys, screenshots or traces were included. Repeat these checks on the selected release candidate.

The [completion plan](APERTURE_COMPLETION_PLAN.md) reserves the changelog and tag for passing release gates. Keep this review separate from published release notes. Team sign-off, approved license terms and the [remaining gates](RELEASE_EVIDENCE.md#gate-review) are open.

## Team C reconciliation

Compared the seven commits in `9e23404..cfaa96b` with the cumulative
checkout. Git credits Soham Banerjee on all seven. Their history remains on
the Team C branch. This review records overlap and omissions without merging
the older implementation.

| Commit | Comparison and decision |
|---|---|
| [a1f2f01](https://github.com/COolAlien35/Aperture/commit/a1f2f01) | Consumer, Compose and tests. Keep the [transactional projection](adr/002-consumer-projection.md), replay handling and [integration suite](INTEGRATION.md). Separate writes in the earlier consumer risk leaving a marker without usage. |
| [51e4afa](https://github.com/COolAlien35/Aperture/commit/51e4afa) | Merge from main and bytecode cleanup. The main parent is already an ancestor of the checkout. Keep generated files out of version control. |
| [a66b546](https://github.com/COolAlien35/Aperture/commit/a66b546) | Formatting of seven Python gateway files. Parsing the before and after versions with Python produced identical syntax trees for every file. |
| [72fe0bd](https://github.com/COolAlien35/Aperture/commit/72fe0bd) and [937e0dc](https://github.com/COolAlien35/Aperture/commit/937e0dc) | Dashboard login and visual redesign. Keep the [authenticated TypeScript dashboard](../dashboard/src/App.tsx), its explicit error states and tenant data. Do not import the older fallback that displays synthetic usage when API calls fail. |
| [5a95231](https://github.com/COolAlien35/Aperture/commit/5a95231) | The [governance API](../gateway/routes/governance.py) implements summaries, forecasts and budget requests. The current dashboard lacks those dedicated views. The older client uses different budget paths and can report successful approval after a failed call. Any future UI must use the current role checks and surface failures. Session attribution, cost per PR and coverage maps remain separate product decisions. No session field was added to the settlement contract. |
| [cfaa96b](https://github.com/COolAlien35/Aperture/commit/cfaa96b) | README diagrams. Keep the [current architecture](ARCHITECTURE.md) and [ledger audit](LEDGER_AUDIT.md) aligned with durable holds and outbox delivery. |

The [v1 dashboard requirements](APERTURE_COMPLETION_PLAN.md) cover tenant
budgets, usage, key management, cache labeling and access control. Verify
cache savings labeling separately. The dashboard reports actual charges
and currently has no per-request estimate of avoided provider costs.
Team review of credit, UI follow-ups and license terms remains open.
