Feature: A browser opens only where a person is there to sign in
  fetch, verify --remote and approve read storage, and the engine, with the person's own sign-in.
  Once its session has ended a new one opens a page in the browser. Without a terminal that page
  would open on the screen of someone who asked for nothing, so the command stops with 77 instead.
  preview's Accept button has no terminal either, but the person who pressed it is there, so its
  approve says --sign-in. The sign-in is a stand-in here, and no command has a terminal.

  Background:
    Given the example project
    And the repository is a git work tree
    And publet's pub is installed
    And storage takes the tenant "documents" for the repository
    And a corpus at "corpus" with its signing key
    And "schryer" approves
    And everything is committed

  Scenario: Accept with an ended session signs in, and approves
    Given pubdoc "preview" "job-applications/globex" "engineering" "cv-pdf" has run
    And the person's session has ended
    When the Accept button's command runs
    Then it ended with 0
    And the sign-in page was opened
    And "job-applications/globex" records version 1 of "engineering", approved by "schryer"

  Scenario Outline: Without a terminal no page opens: <words>
    Given pubdoc "approve" "job-applications/globex" "--yes" has run
    And everything is committed
    And the person's session has ended
    When pubdoc runs here with <words>
    Then it ended with 77
    And no sign-in page was opened
    And it said "run `integrations storage-token` at a terminal"

    Examples:
      | words                                                           |
      | "fetch" "job-applications/globex"                               |
      | "verify" "--remote"                                             |
      | "approve" "job-applications/globex" "--yes"                     |
      | "approve" "job-applications/globex" "--yes" "--sign-in" "--no-input" |

  Scenario: approve takes its tokens before it builds anything
    Given the person's session has ended
    When pubdoc runs here with "approve" "job-applications/globex" "--yes"
    Then it ended with 77
    And nothing was built

  Scenario: The engine's sign-in is asked for before a build too
    Given in "job-applications/project.yml" "automatic: [build, links, spelling, private-info]" becomes "automatic: [build]"
    And the repository makes candidates
    And everything is committed
    And the person's session has ended
    When pubdoc runs here with "approve" "job-applications/globex" "--gate" "gate-1" "--yes"
    Then it ended with 77
    And no sign-in page was opened
    And it said "run `integrations engine-token` at a terminal"
    And nothing was built
