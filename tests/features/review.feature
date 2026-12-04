Feature: pubdoc review runs a doc's automatic review steps
  `pubdoc review --automatic [doc...]` runs every checker the doc's review
  steps name, each once, and prints each one's name, its version, and
  passed, failed or skipped with what it found. build builds every variant
  and layout the doc keeps, and fails on a build error or on a tool's
  warning of a missing font or an unresolved reference. A checker pubdoc
  registers but cannot run yet is skipped, never passed, and a doc with a
  skipped checker is not checked. review exits non-zero unless every doc
  passed. npx and typst are stand-ins here.

  Background:
    Given the example project
    And in "job-applications/project.yml" "automatic: [build, links, spelling, private-info]" becomes "automatic: [build]"

  Scenario: A doc whose checkers all pass
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then it succeeds
    And it prints "job-applications/acme"
    And it prints "build (typst 0.15.1 (stand-in); curvenote 0.17.2): passed"
    And it prints "reviewed 1 doc(s): 1 passed"
    And "job-applications/acme/build/engineering/cv-pdf.pdf" exists

  Scenario: With no doc named, every doc here
    When I run pubdoc "review" "--automatic"
    Then it succeeds
    And it prints "job-applications/globex"
    And it prints "reviewed 2 doc(s): 2 passed"

  Scenario: A build that fails fails the doc
    Given Curvenote fails
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then the exit code is 1
    And it prints "build (typst 0.15.1 (stand-in); curvenote 0.17.2): failed"
    And it prints "curvenote build failed for job-applications/acme"
    And it prints "reviewed 1 doc(s): 1 failed"

  Scenario Outline: A warning that the render is not what the sources ask for fails build
    Given <tool> warns "<warning>"
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then the exit code is 1
    And it prints "build (typst 0.15.1 (stand-in); curvenote 0.17.2): failed"
    And it prints "<warning>"

    Examples:
      | tool      | warning                                         |
      | typst     | warning: unknown font family: tex gyre termes   |
      | Curvenote | Reference not found: fig-overview               |
      | Curvenote | Cross-reference could not be resolved: sec-2    |

  Scenario: Other warnings do not fail build
    Given typst warns "warning: no whitespace before raw text"
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then it succeeds
    And it prints "build (typst 0.15.1 (stand-in); curvenote 0.17.2): passed"
    And it does not print "no whitespace"

  Scenario: A checker pubdoc cannot run yet is skipped, and the doc is not checked
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, spelling, private-info]"
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then the exit code is 1
    And it prints "build (typst 0.15.1 (stand-in); curvenote 0.17.2): passed"
    And it prints "spelling (not yet available): skipped"
    And it prints "private-info (not yet available): skipped"
    And it prints "reviewed 1 doc(s): 1 not checked"

  Scenario: A doc.yml's added checkers run for that doc
    Given the file "job-applications/acme/doc.yml" reads:
      """
      review:
        - {step: checks, automatic: [build, links]}
        - {step: approval, human: {reviewers: 1}}
      """
    When I run pubdoc "review" "--automatic"
    Then the exit code is 1
    And it prints "links (not yet available): skipped"
    And it prints "reviewed 2 doc(s): 1 passed, 1 not checked"

  Scenario: review runs only the automatic steps so far
    When I run pubdoc "review" "job-applications/acme"
    Then the exit code is 2
    And stderr mentions "give --automatic"
