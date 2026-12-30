Feature: Any mix of engines shares the card
  A second chat engine joins the same line and follows the same rules.

  Background:
    Given Strata is loaded with a long conversation
    And Ollama shares the card too

  Scenario: Two chat engines take turns
    When Ollama answers a message
    Then only Ollama is on the card
    When Hermes sends a message
    Then Hermes gets a reply
    And the conversation was restored
    And only Strata is on the card

  Scenario: Three engines are served in the order they asked
    Given ComfyUI is in the middle of a job
    When Ollama is asked without waiting
    And Hermes sends a message without waiting
    And ComfyUI finishes its job
    Then Hermes gets a reply
    And the work ran in this order: image, ollama, chat
