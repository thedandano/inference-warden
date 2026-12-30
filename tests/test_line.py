"""The rules, with a made-up clock."""

import pytest

from inference_warden.rules.line import Admit, Line, SwitchTo, Ticket, Wait, Workload

PATIENCE = 300
IDLE = Workload()


@pytest.fixture(params=[("strata", "comfyui"), ("comfyui", "strata")], ids=["chat", "images"])
def sides(request):
    """Every rule must hold whichever engine has the card."""
    return request.param


@pytest.fixture
def line(sides):
    line = Line(PATIENCE)
    line.give_card_to(sides[0], 0)
    return line


def join(line, engine, now):
    ticket = Ticket(engine, now)
    line.join(ticket)
    return ticket


def running(line, engine, now):
    ticket = join(line, engine, now)
    line.start(ticket)
    return ticket


def test_empty_line_waits(line):
    assert line.decide(0, IDLE) == Wait()


def test_holder_gets_in_at_once_even_beside_its_own_work(line, sides):
    running(line, sides[0], 0)
    ticket = join(line, sides[0], 1)
    assert line.decide(1, IDLE) == Admit((ticket,))


def test_running_work_is_never_cut_off(line, sides):
    running(line, sides[0], 0)
    join(line, sides[1], 1)
    assert line.decide(PATIENCE * 100, IDLE) == Wait()


def test_card_moves_on_as_soon_as_the_holder_is_done(line, sides):
    ticket = running(line, sides[0], 0)
    other = join(line, sides[1], 1)
    line.leave(ticket)
    assert line.decide(2, IDLE) == SwitchTo(other)


def test_holder_keeps_going_until_the_other_has_waited_long_enough(line, sides):
    first = running(line, sides[0], 0)
    other = join(line, sides[1], 10)
    line.leave(first)
    more = join(line, sides[0], 11)
    assert line.decide(10 + PATIENCE - 1, IDLE) == Admit((more,))
    assert line.decide(10 + PATIENCE, IDLE) == SwitchTo(other)


def test_work_queued_inside_the_holder_counts_until_time_is_up(line, sides):
    line.leave(running(line, sides[0], 0))
    other = join(line, sides[1], 0)
    queued = Workload(queued=3)
    assert line.decide(PATIENCE - 1, queued) == Wait(look_again=True)
    assert line.decide(PATIENCE, queued) == SwitchTo(other)


def test_work_that_never_asked_is_not_cut_off(line, sides):
    line.leave(running(line, sides[0], 0))
    join(line, sides[1], 0)
    assert line.decide(PATIENCE * 2, Workload(running=1)) == Wait(look_again=True)


def test_a_job_waiting_for_its_turn_does_not_count_as_running(line, sides):
    line.leave(running(line, sides[0], 0))
    other = join(line, sides[1], 0)
    join(line, sides[0], 1)
    assert line.decide(PATIENCE, Workload(running=1)) == SwitchTo(other)


def test_new_holder_is_served_before_the_card_can_move_again(line, sides):
    ours = join(line, sides[1], 0)
    waited_for_ages = join(line, sides[0], 0)
    line.give_card_to(sides[1], 1000)
    assert line.decide(1000 + PATIENCE * 2, IDLE) == Admit((ours,))
    line.start(ours)
    line.leave(ours)
    assert line.decide(1000 + PATIENCE * 2, IDLE) == SwitchTo(waited_for_ages)


def test_patience_starts_again_after_a_switch(line, sides):
    join(line, sides[0], 0)
    line.give_card_to(sides[1], 1000)
    line.leave(running(line, sides[1], 1000))
    next_one = join(line, sides[1], 1001)
    assert line.decide(1000 + PATIENCE - 1, IDLE) == Admit((next_one,))


def test_first_come_first_served_among_the_others():
    line = Line(PATIENCE)
    line.give_card_to("strata", 0)
    first, _ = join(line, "ollama", 1), join(line, "comfyui", 2)
    assert line.decide(3, IDLE) == SwitchTo(first)


def test_nobody_has_the_card():
    line = Line(PATIENCE)
    ticket = join(line, "strata", 0)
    assert line.could_switch
    assert line.decide(0, IDLE) == SwitchTo(ticket)


def test_leaving_twice_is_harmless(line, sides):
    ticket = join(line, sides[0], 0)
    line.leave(ticket)
    line.leave(ticket)
    assert line.decide(0, IDLE) == Wait()
