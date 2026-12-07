Feature: pubdoc's storage token comes from the person's sign-in
  Storage takes $PUBDOC_STORAGE_TOKEN, else $GITHUB_TOKEN, else the signed-in
  storage token of the person at this machine, from pubint's storage sign-in,
  the session `integrations storage-token` keeps. pubdoc no longer asks gh.
  Its access token lasts five minutes, so pubdoc keeps it four, then asks
  again. The sign-in is a stand-in here.

  Scenario: a set token is used, and nobody is asked to sign in
    Given PUBDOC_STORAGE_TOKEN is "set-token"
    When pubdoc asks for a storage token
    Then the token is "set-token"
    And the sign-in was asked 0 times

  Scenario: without one, the person's signed-in token is used
    Given no storage token is set
    And the sign-in gives "signed-in-token"
    When pubdoc asks for a storage token
    Then the token is "signed-in-token"
    And the sign-in was asked 1 time

  Scenario: the signed-in token is kept four minutes, then asked for again
    Given no storage token is set
    And the sign-in gives "signed-in-token"
    When pubdoc asks for a storage token
    And 200 seconds pass
    And pubdoc asks for a storage token
    Then the sign-in was asked 1 time
    When 40 seconds pass
    And pubdoc asks for a storage token
    Then the sign-in was asked 2 times

  Scenario: a sign-in that fails stops pubdoc, saying why
    Given no storage token is set
    And the sign-in fails with "the browser came back without a code"
    When pubdoc asks for a storage token
    Then it fails with a storage error that mentions "storage sign-in: the browser came back without a code"
