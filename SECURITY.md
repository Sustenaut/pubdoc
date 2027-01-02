# Security

## Reporting a vulnerability

<!-- pubrules:begin report -->

Report it privately through GitHub: [report a vulnerability](https://github.com/Sustenaut/pubdoc/security/advisories/new) (the repository's Security tab, "Report a vulnerability"). Please don't open a public issue for it.

Say which version is affected, how to reproduce it, and what an attacker could do.

<!-- pubrules:end report -->

## Supported versions

<!-- pubrules:begin versions -->

Releases are cut only from `main`, with pubrel. A fix is released as the next version of `pubdoc`. Earlier versions get no separate fixes.

<!-- pubrules:end versions -->

## What pubdoc protects against

pubdoc refuses a signed document or claim that the configured key didn't sign, and
refuses a fetched draft or render whose SHA-256 isn't the one expected. Approval
refuses uncommitted changes in the project and the corpus, unless it is given
`--allow-dirty`. Where the repository
names a drafts tenant (`storage.drafts`), a document that needs a reviewer is
approved only on a sign-off for exactly the bytes the reviewer opened.

Without a drafts tenant there is no sign-off: the approver is whoever
`PUBDOC_APPROVER` or the GitHub sign-in names. A document marked as frozen refuses
changes until someone removes the mark, which a reviewer sees in the pull request.
Templates and checkers are code from your own repository and run with your rights.
Someone who holds the signing key can sign anything. Signed claims hold the
reviewers' email addresses, so these are public where the corpus is.

## What is checked

<!-- pubrules:begin checks -->

| CI checks | Pull request | Merge queue | Push to `main` |
|---|---|---|---|
| The tests pass (`make functional`), and the files pubrules manages are current | yes | yes | yes |
| The Python advisories for the locked dependencies | yes | yes | yes |
| OSV-Scanner: known vulnerabilities in the locked dependencies | yes | yes | yes |
| GitHub's review of the dependencies a change adds | yes | yes | no |
| SonarQube Cloud's scan, which on `main` only reports | yes | no | yes |

CI may skip a check that already passed on the same files. CI may also skip checks for a change to only `audit/`, `docs/`, the changelog, change notes and a release's records and version lines, where no code names what changed.

`ci.yml` has these jobs too:

- `release`, on a pull request, runs `pubrel check`, which holds that a change to the code records what it changes and that a release is signed and has the version its changes require. On a push to `main` it tags the version that was released, which it has the right to do.

The other workflows:

- `integrations.yml` runs on a pull request, in the merge queue and on a push to `main`.
- `wheel.yml` runs when a release is published and when a person starts it.

<!-- pubrules:end checks -->

## How a release is made

<!-- pubrules:begin releases -->

`pubrel prepare` makes a release's signed record and a pull request that carries it. The release is tagged once that is merged into `main`.

The release's record is signed with a key release.json lists for `schryer`. release.json names no security check to run as the release is cut. CI audits the locked dependencies before that, on every pull request.

`wheel.yml` builds the wheel from the release's tag and attaches it to the release on GitHub. It uploads the same file to PyPI by trusted publishing, so no PyPI token is stored.

What each release's record holds is in [CHANGELOG.md](https://github.com/Sustenaut/pubdoc/blob/main/CHANGELOG.md).

<!-- pubrules:end releases -->
