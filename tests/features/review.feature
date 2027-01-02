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
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, private-info]"
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then the exit code is 1
    And it prints "build (typst 0.15.1 (stand-in); curvenote 0.17.2): passed"
    And it prints "private-info (not yet available): skipped"
    And it prints "reviewed 1 doc(s): 1 not checked"

  Scenario: A doc.yml's added checkers run for that doc
    Given the file "job-applications/acme/doc.yml" reads:
      """
      review:
        - {step: checks, automatic: [build, private-info]}
        - {step: approval, human: {reviewers: 1}}
      """
    When I run pubdoc "review" "--automatic"
    Then the exit code is 1
    And it prints "private-info (not yet available): skipped"
    And it prints "reviewed 2 doc(s): 1 passed, 1 not checked"

  Scenario: review runs only the automatic steps so far
    When I run pubdoc "review" "job-applications/acme"
    Then the exit code is 2
    And stderr mentions "give --automatic"

  Scenario: links fails on a link that does not answer and on a {pub} role naming no publet
    Given the file "job-applications/acme/letter.md" reads "# Motivation\nSee https://acme.example/jobs/42, our paper (https://gone.example/p), {pub}`rust` and http://plain.example."
    When the links checker reads "job-applications/acme" with "https://gone.example/p" answering 404
    Then the checker's result is "failed"
    And the checker found "job-applications/acme/letter.md:2: https://gone.example/p: HTTP 404"
    And the checker found "job-applications/acme/letter.md:2: {pub}`rust` names no publet in publets-local.json"
    And the checker noted "job-applications/acme/letter.md:2: http://plain.example: not https, not tried"
    And the checker asked for "https://acme.example/jobs/42" and "https://gone.example/p", each once

  Scenario: links that can't try its https links is unchecked, and still reads its {pub} roles
    Given the file "job-applications/acme/letter.md" reads "# Motivation\nSee https://acme.example/jobs/42 and {pub}`rust`."
    When the links checker reads "job-applications/acme" unchecked, because "exit unavailable: offline"
    Then the checker's result is "failed"
    And the checker found "job-applications/acme/letter.md:2: {pub}`rust` names no publet in publets-local.json"
    And the checker noted "exit unavailable: offline"
    And the checker asked for nothing

  Scenario: links with nothing else to say is unchecked when it can't try its https links
    Given the file "job-applications/acme/letter.md" reads "# Motivation\nSee https://acme.example/jobs/42."
    When the links checker reads "job-applications/acme" unchecked, because "no egress attached"
    Then the checker's result is "unchecked"
    And the checker noted "no egress attached"
    And the checker asked for nothing

  Scenario: links through an egress says where its requests left from
    Given the file "job-applications/acme/letter.md" reads "# Motivation\nSee https://acme.example/jobs/42."
    When the links checker reads "job-applications/acme" through the egress of "home-node"
    Then the checker's result is "passed"
    And the checker noted "tried through the egress of home-node"

  Scenario: links passes when every link answers and every {pub} role names a publet
    When the links checker reads "job-applications/acme" with every link answering
    Then the checker's result is "passed"

  Scenario: spelling fails on a misspelling codespell knows
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, spelling]"
    And codespell is installed
    And the file "job-applications/acme/letter.md" reads "# Motivation\n\nI would recieve your answer gladly."
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then the exit code is 1
    And it prints "spelling (codespell 2.4.3): failed"
    And it prints "job-applications/acme/letter.md:3: recieve ==> receive"

  Scenario: spelling leaves the project's own words alone
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, spelling]"
    And codespell is installed
    And the file "job-applications/acme/letter.md" reads "# Motivation\n\nI would recieve your answer gladly."
    And the file "job-applications/words.txt" reads "recieve"
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then it succeeds
    And it prints "spelling (codespell 2.4.3): passed"

  Scenario: Without codespell, spelling is skipped and the doc is not checked
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, spelling]"
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then the exit code is 1
    And it prints "spelling (codespell: not installed): skipped"
    And it prints "reviewed 1 doc(s): 1 not checked"

  Scenario: links says so when there is no publets-local.json for a {pub} role
    Given the file "job-applications/acme/letter.md" reads "# Motivation\nWe use {pub}`python`."
    And the file "publets-local.json" is gone
    When the links checker reads "job-applications/acme" with every link answering
    Then the checker's result is "failed"
    And the checker found "job-applications/acme/letter.md:2: {pub}`python`: there is no publets-local.json above the doc to name publets"

  Scenario: links resolves a {pub} role as the plugin does: its plural, in any case
    Given the file "job-applications/acme/letter.md" reads "# Motivation\nWe use {pub}`Python` and many {pub}`python+`."
    When the links checker reads "job-applications/acme" with every link answering
    Then the checker's result is "passed"

  Scenario: spelling leaves the words inside a link alone
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, spelling]"
    And codespell is installed
    And the file "job-applications/acme/letter.md" reads "# Motivation\n\nSee https://ore.example.org/recieve for more."
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then it succeeds
    And it prints "spelling (codespell 2.4.3): passed"

  Scenario: A frozen doc runs only build; its other checkers are skipped as frozen, which passes
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, links, spelling]"
    And the file "job-applications/acme/doc.yml" reads "frozen: true"
    When I run pubdoc "review" "--automatic" "job-applications/acme"
    Then it succeeds
    And it prints "build (typst 0.15.1 (stand-in); curvenote 0.17.2): passed"
    And it prints "links: skipped (frozen as sent)"
    And it prints "spelling: skipped (frozen as sent)"
    And it prints "reviewed 1 doc(s): 1 passed"

  Scenario: --only runs just the named checkers of each doc's
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, links]"
    When I run pubdoc "review" "--automatic" "--only" "links" "job-applications/acme"
    Then it succeeds
    And it prints "links (pubint"
    And it does not print "build ("

  Scenario: --advisory says a checker's findings as notes that block nothing
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, spelling]"
    And codespell is installed
    And the file "job-applications/acme/letter.md" reads "# Motivation\n\nI would recieve your answer gladly."
    When I run pubdoc "review" "--automatic" "--advisory" "spelling" "job-applications/acme"
    Then it succeeds
    And it prints "spelling (codespell 2.4.3): passed (advisory)"
    And it prints "note: advisory: job-applications/acme/letter.md:3: recieve ==> receive"
    And it prints "reviewed 1 doc(s): 1 passed"

  Scenario: --json writes each result as a fact
    When I run pubdoc "review" "--automatic" "--json-file" "facts.jsonl" "job-applications/acme"
    Then it succeeds
    And "facts.jsonl" holds one fact for "job-applications/acme" "build" "passed"

  Scenario: --json keeps an advisory checker's own verdict
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, spelling]"
    And codespell is installed
    And the file "job-applications/acme/letter.md" reads "# Motivation\n\nI would recieve your answer gladly."
    When I run pubdoc "review" "--automatic" "--only" "spelling" "--advisory" "spelling" "--json-file" "facts.jsonl" "job-applications/acme"
    Then it succeeds
    And it prints "spelling (codespell 2.4.3): passed (advisory)"
    And "facts.jsonl" holds one advisory fact for "job-applications/acme" "spelling" "failed" finding "job-applications/acme/letter.md:3: recieve ==> receive"

  Scenario: --egress with no node attached leaves links unchecked, which blocks nothing
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, links]"
    When I run pubdoc "review" "--automatic" "--only" "links" "--egress" "" "job-applications/acme"
    Then it succeeds
    And it prints "links (pubint "
    And it prints "): unchecked"
    And it prints "note: no egress attached"
    And it prints "reviewed 1 doc(s): 1 unchecked"

  Scenario: --egress through a node that can't be used now says why
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, links]"
    And tailscale says "home-node" is online "false" and the exit in use
    When I run pubdoc "review" "--automatic" "--only" "links" "--egress" "home-node" "job-applications/acme"
    Then it succeeds
    And it prints "note: exit unavailable: offline"
    And it prints "reviewed 1 doc(s): 1 unchecked"

  Scenario: --egress through the node in use tries links from there
    Given in "job-applications/project.yml" "automatic: [build]" becomes "automatic: [build, links]"
    And tailscale says "home-node" is online "true" and the exit in use
    When I run pubdoc "review" "--automatic" "--only" "links" "--egress" "home-node" "job-applications/acme"
    Then it succeeds
    And it prints "note: tried through the egress of home-node"
    And it prints "reviewed 1 doc(s): 1 passed"

  Scenario: --only or --advisory naming no checker is refused
    When I run pubdoc "review" "--automatic" "--only" "links-check"
    Then the exit code is 2
    And stderr mentions "no checker 'links-check'"
