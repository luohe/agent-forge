@agent-v2 @authenticated @preview-app-runtime @agent-backend-runtime
Feature: Agent v2 Preview app container runtime
  # These scenarios exercise the App container runtime behind the Agent v2
  # Preview panel: browser ↔ Console API ↔ Node Agent ↔ Runner (3-hop SSE), one
  # container + local file space per App, one ClaudeSDKClient per session. They
  # require a real runtime backend + a healthy App node, so they are gated behind
  # @agent-backend-runtime and run with E2E_START_AGENT_BACKEND=1 (or an
  # AGENT_BACKEND_BASE_URL pointing at a live node). Without that environment the
  # runtime-backend Given fails with remediation — it is never silently skipped.

  @core @stable-model
  Scenario: Cold start, multi-turn, stop, and refresh recover
    Given I am signed in as the default E2E admin
    And the Agent Builder stable chat model is available
    And the Agent v2 runtime backend is available
    And a runnable Agent v2 test agent has been created via API
    When I open the Agent v2 configure page
    And I switch to the Agent v2 Preview mode
    And I send the Agent v2 preview message "inspect the workspace"
    Then the Agent v2 preview response should stream to completion
    And the Agent v2 preview should accept the first message event before any answer text
    When I send the Agent v2 preview message "and summarize what you found"
    Then the Agent v2 preview conversation should keep both turns
    When I stop the current Agent v2 preview run
    Then the stopped Agent v2 preview run should keep its partial text without a failure notice
    When I restart the Agent v2 preview
    Then the Agent v2 preview conversation should be empty

  @core
  Scenario: A message to an unavailable node surfaces a retryable notice
    Given I am signed in as the default E2E admin
    And the Agent v2 runtime backend is available
    And a runnable Agent v2 test agent has been created via API
    And the bound App node is unavailable
    When I open the Agent v2 configure page
    And I switch to the Agent v2 Preview mode
    Then the Agent v2 preview should show the unavailable notice with a retry action
    And the Agent v2 preview input should be disabled

  @core @stable-model
  Scenario: Two Apps keep separate preview sessions
    Given I am signed in as the default E2E admin
    And the Agent Builder stable chat model is available
    And the Agent v2 runtime backend is available
    And two runnable Agent v2 test agents have been created via API
    When I open the first Agent v2 preview and send "remember the number 41"
    And I open the second Agent v2 preview and send "remember the number 99"
    Then each Agent v2 preview should only recall its own number
