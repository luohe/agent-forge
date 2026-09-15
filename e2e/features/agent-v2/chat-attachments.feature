@agent-v2 @authenticated @agent-backend-runtime @chat-attachments
Feature: Agent v2 chat attachments
  # Executable contracts for the shared Preview/Published attachment composer.
  # Missing or incomplete runtime routes fail; scenarios are never silently skipped.

  @preview-app-runtime @external-model @stable-model
  Scenario: Preview sends attachments and restores their actions after refresh
    Given I am signed in as the default E2E admin
    And the Agent Builder stable chat model is available
    And the Agent v2 runtime backend is available
    And a runnable Agent v2 test agent has been created via API
    When I open the Agent v2 configure page
    And I switch to the Agent v2 Preview mode
    And I attach the Agent v2 chat image and document
    Then the Agent v2 chat send action should be gated while attachments upload
    When I send the Agent v2 chat attachments with message "Inspect these E2E attachments."
    Then the Agent v2 chat should show the image and document attachments
    When I refresh the current page
    Then the Agent v2 chat should show the image and document attachments
    When I open the Agent v2 chat image attachment
    Then the Agent v2 chat image preview should be visible
    When I download the Agent v2 chat document attachment
    Then the Agent v2 chat document should be downloaded

  @preview-app-runtime @stable-model
  Scenario: Preview prevents send when an attachment upload fails
    Given I am signed in as the default E2E admin
    And the Agent Builder stable chat model is available
    And the Agent v2 runtime backend is available
    And a runnable Agent v2 test agent has been created via API
    When I open the Agent v2 configure page
    And I switch to the Agent v2 Preview mode
    And the Agent v2 chat attachment upload endpoint will fail
    And I attach the Agent v2 chat document
    Then the Agent v2 chat should show the failed attachment
    And the Agent v2 chat send action should be disabled

  @web-app-runtime @external-model @web-app-access @published-web-app @stable-model
  Scenario: Published Web app sends attachments and restores their actions after refresh
    Given I am signed in as the default E2E admin
    And the Agent Builder stable chat model is available
    And the Agent v2 runtime backend is available
    And a runnable Agent v2 test agent has been created via API
    And the Agent v2 draft has been published via API
    And Agent v2 Web app access has been enabled via API
    When I open the Agent v2 configure page from the Agent Roster
    And I switch to the Agent v2 Access Point section
    And I launch the Agent v2 Web app
    And I attach the Agent v2 chat image and document in the Web app
    Then the Agent v2 Web app chat send action should be gated while attachments upload
    When I send the Agent v2 Web app chat attachments with message "Inspect these E2E attachments."
    Then the Agent v2 Web app chat should show the image and document attachments
    When I refresh the Agent v2 Web app
    Then the Agent v2 Web app chat should show the image and document attachments
    When I open the Agent v2 Web app chat image attachment
    Then the Agent v2 Web app chat image preview should be visible
    When I download the Agent v2 Web app chat document attachment
    Then the Agent v2 Web app chat document should be downloaded

  @web-app-runtime @web-app-access @published-web-app @stable-model
  Scenario: Published Web app prevents send when an attachment upload fails
    Given I am signed in as the default E2E admin
    And the Agent Builder stable chat model is available
    And the Agent v2 runtime backend is available
    And a runnable Agent v2 test agent has been created via API
    And the Agent v2 draft has been published via API
    And Agent v2 Web app access has been enabled via API
    When I open the Agent v2 configure page from the Agent Roster
    And I switch to the Agent v2 Access Point section
    And I launch the Agent v2 Web app
    And the Agent v2 Web app chat attachment upload endpoint will fail
    And I attach the Agent v2 chat document in the Web app
    Then the Agent v2 Web app chat should show the failed attachment
    And the Agent v2 Web app chat send action should be disabled
