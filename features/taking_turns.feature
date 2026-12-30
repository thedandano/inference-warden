Feature: One engine holds the graphics card at a time
  Hermes chats through Strata and makes images through ComfyUI on the same card.

  Background:
    Given Strata is loaded with a long conversation

  Scenario: Hermes makes an image and carries on
    When ComfyUI runs a job
    And Hermes sends a message
    Then Hermes gets a reply
    And the conversation was restored
    And no saved conversation is left behind

  Scenario: Several image jobs cost one swap
    When ComfyUI runs 3 jobs
    And Hermes sends a message
    Then the model was unloaded 1 time
    And the model was loaded 1 time

  Scenario: Images without any chatting never reload the model
    When ComfyUI runs 3 jobs
    Then the model was loaded 0 times

  Scenario: A message waits for the image that is being made
    Given ComfyUI is in the middle of a job
    When Hermes sends a message without waiting
    Then Hermes is still waiting
    When ComfyUI finishes its job
    Then Hermes gets a reply

  Scenario: An image job waits for the reply that is being written
    Given Hermes is in the middle of a reply
    When ComfyUI asks for the card without waiting
    Then the model is still loaded
    When the reply finishes
    Then ComfyUI gets the card

  Scenario: A long image queue lets a patient chat in
    Given ComfyUI is in the middle of a job
    And everyone has run out of patience
    When Hermes sends a message without waiting
    And ComfyUI asks for the card without waiting
    And ComfyUI finishes its job
    Then Hermes gets a reply
    And the work ran in this order: image, chat, image

  Scenario: A busy chat lets a patient image job in
    Given Hermes is in the middle of a reply
    And everyone has run out of patience
    When ComfyUI asks for the card without waiting
    And Hermes sends a message without waiting
    And the reply finishes
    Then Hermes gets a reply
    And the work ran in this order: chat, image, chat

  Scenario: Nobody is left to answer
    Given ComfyUI is in the middle of a job
    When Hermes sends a message without waiting
    And Hermes hangs up
    And ComfyUI finishes its job
    Then the model was loaded 0 times
