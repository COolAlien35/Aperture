# Contributor and release review · 19 December 2026

Review covers [fa6c8f6](https://github.com/COolAlien35/Aperture/commit/fa6c8f6e5aea2fd160bcbe67cf3f2369e312dc93) and the four [branch tips](RELEASE_EVIDENCE.md#branch-and-attribution-review). The examples below identify authorship in Git and associated GitHub accounts. Maintainers still need to confirm credit and ownership.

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

The project [LICENSE](../LICENSE) is blank following the explicit removal of MIT terms. Owner approval of project terms remains open. The [dependency inventory](DEPENDENCIES.md) records 48 Python pins and 49 dashboard runtime entries, with upstream notices for five direct dashboard packages. Recheck the final artifact and its SBOM for additional notices. Verify ownership or permission for the two legacy PNG diagrams and review any imported dashboard assets before redistribution.

## Release summary for review

The reviewed tree supports bounded text chat, tenant budgets, settlement replay and a dashboard. [Known limits](API.md) include unsupported tools and multimodal requests. [Benchmark evidence](PERFORMANCE.md) shows 268.205 ms JSON gateway p95 and 22.22% cache reduction. Both missed target. AWS throughput, spend and live restore remain unverified.

[Hosted CI](https://github.com/COolAlien35/Aperture/actions/runs/50455665946) passed at fa6c8f6. The dashboard-browser-results artifact contained only the [SDK settlement log](evidence/p18/fa6c8f6/sdk.txt) and [three passing browser checks](evidence/p18/fa6c8f6/browser.txt). These copies preserve the original bytes with text extensions. Verify them with `shasum -a 256 -c SHA256SUMS` in their directory. No demo keys, screenshots or traces were included. Repeat these checks on the selected release candidate.

The [completion plan](APERTURE_COMPLETION_PLAN.md) reserves the changelog and tag for passing release gates. Keep this review separate from published release notes. Team sign-off, approved license terms and the [remaining gates](RELEASE_EVIDENCE.md#gate-review) are open.
