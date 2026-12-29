Feature: The disk is the last resort
  Saved conversations live in memory, and only when saving is worth it.

  Scenario: A short conversation is not saved
    Given Strata is loaded with a short conversation
    When ComfyUI runs a job
    Then the conversation was not saved

  Scenario: Memory is too tight to save
    Given Strata is loaded with a long conversation
    And the PC is almost out of memory
    When ComfyUI runs a job
    Then the conversation was not saved
    When Hermes sends a message
    Then Hermes gets a reply

  Scenario: Only the newest conversation is kept
    Given Strata is loaded with a long conversation
    And an old saved conversation was left behind
    When ComfyUI runs a job
    Then 1 saved conversation exists
