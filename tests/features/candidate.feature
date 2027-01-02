Feature: A candidate: a doc's drafts for its reviewers, and the gates they sign off on
  On main, after a merge, candidate runs each changed doc's automatic checkers,
  builds each variant, writes its renders and the findings to the project's drafts
  tenant (never kept: the tenant's expiry removes them), and opens a gate on the
  engine for each reviewer the doc's human steps need, for each variant. A gate's
  plan names the renders by their SHA-256, which is their address. Storage and the
  engine are stand-ins here.

  Background:
    Given the example project
    And in "job-applications/project.yml" "automatic: [build, links, spelling, private-info]" becomes "automatic: [build]"
    And the repository is a git work tree
    And storage takes the drafts tenant "documents-drafts" for the repository
    And the engine takes gates for the repository
    And everything is committed

  Scenario: Each variant's drafts go to the drafts tenant, not kept, with a gate per reviewer
    When I run pubdoc "candidate" "job-applications/acme" "--json-file" "candidates.json" "--yes"
    Then it succeeds
    And it prints "job-applications/acme"
    And it prints "build ("
    And it prints "engineering: candidate "
    And it prints "1 gate(s) for docs-reviewers: gate-1"
    And it prints "research: candidate "
    And it prints "2 candidate(s)"
    And storage holds 7 drafts, none kept
    And the engine holds 2 gates for "docs-reviewers", each for 168 hours
    And each gate's plan names its renders by the sha256 storage holds them under
    And "candidates.json" names the gates "gate-1" and "gate-2"

  Scenario: --dry-run says what it would make, and makes nothing
    When I run pubdoc "candidate" "job-applications/acme" "--dry-run"
    Then it succeeds
    And it prints "plan: job-applications/acme: drafts of engineering, research in"
    And it prints "1 gate(s) for docs-reviewers on each"
    And storage holds 0 drafts, none kept
    And the engine holds 0 gates for "docs-reviewers", each for 168 hours

  Scenario: Two reviewers are two gates for each variant
    Given in "job-applications/project.yml" "human: {reviewers: 1}" becomes "human: {reviewers: 2}"
    And in "job-applications/project.yml" "reviewers: [schryer]" becomes "reviewers: [schryer, another]"
    And everything is committed
    When I run pubdoc "candidate" "job-applications/globex" "--yes"
    Then it succeeds
    And the engine holds 2 gates for "docs-reviewers", each for 168 hours

  Scenario: A frozen doc is no candidate
    Given the file "job-applications/globex/doc.yml" reads "frozen: true\nvariants: [engineering]\nlayouts: [letter-pdf, cv-pdf]"
    And everything is committed
    When I run pubdoc "candidate" "job-applications/globex" "--yes"
    Then it succeeds
    And it prints "job-applications/globex: frozen as sent, no candidate"
    And the engine holds 0 gates for "docs-reviewers", each for 168 hours

  Scenario: --since takes only the docs a change touches
    Given the file "job-applications/globex/note.md" reads "a change"
    And everything is committed
    When I run pubdoc "candidate" "--since" "HEAD~1" "--yes"
    Then it succeeds
    And it prints "job-applications/globex"
    And it does not print "job-applications/acme"

  Scenario: Committing an approval makes no new candidate of the doc
    Given the file "job-applications/globex/versions/versions.yml" reads "versions: []"
    And everything is committed
    When I run pubdoc "candidate" "--since" "HEAD~1" "--yes"
    Then it succeeds
    And it prints "no docs changed: no candidates"

  Scenario: Nothing changed is no candidate
    When I run pubdoc "candidate" "--since" "HEAD" "--yes"
    Then it succeeds
    And it prints "no docs changed: no candidates"

  Scenario: A project with no drafts tenant is refused
    Given the repository's pubdoc.yml names no drafts tenant
    When I run pubdoc "candidate" "job-applications/globex" "--yes"
    Then the exit code is 65
    And stderr mentions "names no drafts tenant"

  Scenario: Outside a GitHub Actions job with id-token there is no token
    Given no drafts token is given
    When I run pubdoc "candidate" "job-applications/globex" "--yes"
    Then the exit code is 77
    And stderr mentions "candidate runs in a GitHub Actions job with id-token: write"
