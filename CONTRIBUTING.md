# Contributing to Aperture

Anyone can propose a change by opening a pull request. The Aperture
maintainers review changes and decide what to merge into `main`.

1. Fork the repository and create a branch from `main`.
2. Keep the change focused. Link the issue or tracker item when one exists.
3. Run the relevant checks from the [CI guide](docs/CI.md). To try the
   gateway and dashboard together, use the [mock demo](docs/DEMO.md).
4. Open a pull request into `COolAlien35/Aperture:main`. Explain what
   changed, why, and which checks passed. Include migration or rollback
   details if the change affects deployments or stored data.
5. Respond to review feedback. GitHub requires passing checks and an
   approval before merge. Changes to paths listed in
   [CODEOWNERS](.github/CODEOWNERS) require code-owner approval. New commits
   can dismiss an earlier approval.

Submit contributions you have permission to share under the
[MIT License](LICENSE). Keep the applicable copyright and license notices
for any third-party code or assets you include. Use mock data and disposable
demo keys in examples and test evidence.
