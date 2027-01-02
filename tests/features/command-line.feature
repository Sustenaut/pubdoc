Feature: pubdoc's command line says what each command is for, and ends with a code that says why
  It is built with pubcli, whose own suite covers what every program of ours does alike. What a
  command runs decides who it is for: preview's page has a button that signs with the person's key,
  and open never ends, so neither is offered to an LLM.

  Background:
    Given the example project

  Scenario: What signs is a person's, and what only the docs workflow runs is offered to nobody
    When I run pubdoc "--describe"
    Then the commands are:
      | command     | writes | for         |
      | approve     | remote | person      |
      | build       | no     | person, llm |
      | candidate   | remote | machine     |
      | check       | no     | person, llm |
      | compare     | no     | person, llm |
      | corpus init | remote | person      |
      | fetch       | no     | person, llm |
      | init        | local  | person, llm |
      | linkedin    | no     | person, llm |
      | list        | no     | person, llm |
      | new-project | local  | person, llm |
      | open        | no     | person      |
      | preview     | no     | person      |
      | review      | no     | person, llm |
      | variants    | no     | person, llm |
      | verify      | no     | person, llm |
      | versions    | no     | person, llm |

  Scenario: preview's help warns what its Accept button does
    When I run pubdoc "preview" "--help"
    Then it succeeds
    And it prints "signs a version"

  Scenario Outline: The exit code says what stopped a command
    When I run pubdoc <words>
    Then the exit code is <code>
    And stderr mentions "<said>"

    Examples:
      | code | words                                                               | said                                    |
      | 2    | "build" "job-applications" "--variant" "research"                   | --variant and --layout need one doc     |
      | 2    | "build" "job-applications/acme" "--variant" "nobody"                | has nothing to build for nobody         |
      | 2    | "build" "job-applications/acme" "--date" "2026-02-30"               | --date 2026-02-30 is not a date         |
      | 2    | "approve" "job-applications/acme" "--variant" "nobody"              | has no variant nobody                   |
      | 2    | "approve" "job-applications/acme" "--date" "20260102"               | --date 20260102 is not a date           |
      | 2    | "corpus" "init" "nowhere"                                           | nowhere is not a project                |
      | 2    | "fetch" "job-applications/acme" "first"                             | 'first' is not a version's number       |
      | 66   | "fetch" "job-applications/acme" "3"                                 | has no such version                     |
      | 66   | "check" "nowhere"                                                   | nowhere does not exist                  |
      | 66   | "compare" "nowhere.pdf" "other.pdf"                                 | nowhere.pdf does not exist              |

  Scenario: What Curvenote and typst say goes to stderr, and stdout is pubdoc's own result
    When I run pubdoc "build" "job-applications/globex"
    Then it succeeds
    And stderr mentions "curvenote says it built"
    And it does not print "says it built"
    And it prints "built job-applications/globex/build/engineering/cv-pdf.pdf"

  Scenario: --check says what init would write, and writes nothing
    When I run pubdoc "init" "--check"
    Then the exit code is 1
    And it prints "init would write pubdoc and requirements-pubdoc.txt"
    And "requirements-pubdoc.txt" does not exist

  Scenario: --check is satisfied once init has run
    Given pubdoc "init" has run
    When I run pubdoc "init" "--check"
    Then it succeeds

  Scenario: --check says what new-project would write, and writes nothing
    When I run pubdoc "new-project" "notes" "--check"
    Then the exit code is 1
    And it prints "new-project would write notes/project.yml"
    And "notes" does not exist

  Scenario: The suite runs the versions that pubdoc's users get
    When each package pubdoc requires is looked up
    Then it is installed at a version pubdoc allows
