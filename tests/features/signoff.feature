Feature: Approving a doc on its reviewers' sign-off
  Where a repository makes candidates (its pubdoc.yml names storage.drafts), a doc with a
  human review step is approved only on the gates its candidate opened: approve reads each
  with the approver's own engine token, needs as many distinct reviewers (by subject) as
  the step does, signs the drafts the reviewers saw, records each decision in a review
  claim, and deletes the drafts after. pub, storage and the engine are stand-ins here.

  Background:
    Given the example project
    And in "job-applications/project.yml" "automatic: [build, links, spelling, private-info]" becomes "automatic: [build]"
    And the repository is a git work tree
    And publet's pub is installed
    And storage takes the documents and drafts tenants for the repository
    And the engine takes gates for the repository
    And a corpus at "corpus" with its signing key
    And "schryer" approves
    And everything is committed
    And pubdoc "candidate" "job-applications/globex" "--yes" has run

  Scenario: The reviewed drafts are signed, each decision in a review claim, and the drafts deleted
    Given the reviewer "sub-ann" ("ann@example.org") approved gate "gate-1"
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-1" "--yes"
    Then it succeeds
    And it prints "signed off by 1 reviewer(s) on candidate"
    And it prints "sub-ann"
    And it does not print "ann@example.org"
    And "job-applications/globex" records version 1 of "engineering", approved by "schryer"
    And the version's renders are the drafts its candidate made
    And "corpus/publets/doc.job-applications.globex.engineering/publet.json" contains "review-approval"
    And "corpus/publets/doc.job-applications.globex.engineering/publet.json" contains "ann@example.org"
    And "corpus/publets/doc.job-applications.globex.engineering/publet.json" contains "review-checks"
    And the drafts are deleted

  Scenario: The plan names the drafts it signs and will delete
    Given the reviewer "sub-ann" ("ann@example.org") approved gate "gate-1"
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-1" "--dry-run"
    Then it succeeds
    And it prints "the drafts 1 reviewer(s) approved as candidate"
    And it prints "then deletes the candidate's drafts:"
    And it prints "globex-engineering-cv-pdf.pdf"
    And no draft is deleted

  Scenario: The plan names no draft to delete with --keep-drafts
    Given the reviewer "sub-ann" ("ann@example.org") approved gate "gate-1"
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-1" "--dry-run" "--keep-drafts"
    Then it succeeds
    And it does not print "deletes"

  Scenario: --keep-drafts leaves them
    Given the reviewer "sub-ann" ("ann@example.org") approved gate "gate-1"
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-1" "--keep-drafts" "--yes"
    Then it succeeds
    And no draft is deleted

  Scenario: Without its gates a doc with reviewers is refused
    When I run pubdoc "approve" "job-applications/globex" "--yes"
    Then the exit code is 2
    And stderr mentions "give the gates its candidate opened"

  Scenario: A gate still awaiting is not a sign-off
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-1" "--yes"
    Then the exit code is 1
    And stderr mentions "0 distinct reviewer(s) approved, and its human steps need 1 (1 gate(s) still awaiting)"

  Scenario: A declined gate refuses the lot
    Given the reviewer "sub-ann" ("ann@example.org") declined gate "gate-1"
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-1" "--yes"
    Then the exit code is 1
    And stderr mentions "gate gate-1 was declined"

  Scenario: Two gates one person decided are one reviewer
    Given in "job-applications/project.yml" "human: {reviewers: 1}" becomes "human: {reviewers: 2}"
    And in "job-applications/project.yml" "reviewers: [schryer]" becomes "reviewers: [schryer, another]"
    And everything is committed
    And pubdoc "candidate" "job-applications/globex" "--yes" has run
    And the reviewer "sub-ann" ("ann@example.org") approved gate "gate-2"
    And the reviewer "sub-ann" ("ann@example.org") approved gate "gate-3"
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-2" "--gate" "gate-3" "--yes"
    Then the exit code is 1
    And stderr mentions "1 distinct reviewer(s) approved, and its human steps need 2"

  Scenario: Two reviewers are a sign-off of two
    Given in "job-applications/project.yml" "human: {reviewers: 1}" becomes "human: {reviewers: 2}"
    And in "job-applications/project.yml" "reviewers: [schryer]" becomes "reviewers: [schryer, another]"
    And everything is committed
    And pubdoc "candidate" "job-applications/globex" "--yes" has run
    And the reviewer "sub-ann" ("ann@example.org") approved gate "gate-2"
    And the reviewer "sub-bob" ("bob@example.org") approved gate "gate-3"
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-2" "--gate" "gate-3" "--yes"
    Then it succeeds
    And it prints "signed off by 2 reviewer(s)"

  Scenario: A plan that is not the one its SHA-256 names is refused
    Given the reviewer "sub-ann" ("ann@example.org") approved gate "gate-1"
    And the engine shows gate "gate-1" with another plan text
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-1" "--yes"
    Then the exit code is 1
    And stderr mentions "gate gate-1's plan is not the one its SHA-256 names"

  Scenario: A gate the engine will not show is refused
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-9" "--yes"
    Then the exit code is 69
    And stderr mentions "the engine would not show gate gate-9: 403 not-your-request"

  Scenario: A doc changed since its candidate is refused
    Given the reviewer "sub-ann" ("ann@example.org") approved gate "gate-1"
    And the file "job-applications/globex/note.md" reads "a later change"
    And everything is committed
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-1" "--yes"
    Then the exit code is 1
    And stderr mentions "has changed since the commit its candidate was made from"

  Scenario: A variant approved after the first one's version is committed needs no new candidate
    Given pubdoc "candidate" "job-applications/acme" "--yes" has run
    And the reviewer "sub-ann" ("ann@example.org") approved gate "gate-2"
    And the reviewer "sub-ann" ("ann@example.org") approved gate "gate-3"
    And pubdoc "approve" "job-applications/acme" "--variant" "engineering" "--gate" "gate-2" "--gate" "gate-3" "--yes" has run
    And everything is committed
    When I run pubdoc "approve" "job-applications/acme" "--variant" "research" "--gate" "gate-2" "--gate" "gate-3" "--yes"
    Then it succeeds
    And "job-applications/acme" records version 1 of "research", approved by "schryer"

  Scenario: --gate for a doc approved as before is refused
    Given the repository's pubdoc.yml names no drafts tenant
    When I run pubdoc "approve" "job-applications/globex" "--gate" "gate-1" "--yes"
    Then the exit code is 2
    And stderr mentions "--gate is for a doc whose candidates have reviewers"
