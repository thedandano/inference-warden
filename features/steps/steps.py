"""The words used in the feature files."""

import asyncio

from behave import given, register_type, then, when

register_type(Count=int)
MOMENT_S = 0.02


def run(context, work):
    return context.loop.run_until_complete(asyncio.wait_for(work, timeout=5))


def let_time_pass(context):
    run(context, asyncio.sleep(MOMENT_S))


@given("Strata is loaded with a long conversation")
def long_conversation(context):
    context.world.engine.tokens = 36_000


@given("Strata is loaded with a short conversation")
def short_conversation(context):
    context.world.engine.tokens = 2_000


@given("the PC is almost out of memory")
def low_memory(context):
    context.world.ram_available_gb = 3.2


@given("an old saved conversation was left behind")
def old_file(context):
    (context.world.dir / "warden-strata-1.bin").write_bytes(b"old")


@given("everyone has run out of patience")
def no_patience(context):
    context.world.patience(0)


@given("ComfyUI is in the middle of a job")
def job_running(context):
    context.finish = asyncio.Event()
    context.jobs.append(context.loop.create_task(context.world.job(context.finish)))
    let_time_pass(context)


@given("Hermes is in the middle of a reply")
def reply_running(context):
    context.finish = asyncio.Event()
    context.reply = context.loop.create_task(context.world.chat(context.finish))
    let_time_pass(context)


@when("ComfyUI runs a job")
def one_job(context):
    run(context, context.world.job())


@when("ComfyUI runs {count:Count} jobs")
def many_jobs(context, count):
    for _ in range(count):
        run(context, context.world.job())


@when("ComfyUI finishes its job")
@when("the reply finishes")
def finish(context):
    context.finish.set()


@when("ComfyUI asks for the card without waiting")
def ask_for_card(context):
    context.jobs.append(context.loop.create_task(context.world.job()))
    let_time_pass(context)


@when("Hermes sends a message")
def message(context):
    context.message = context.loop.create_task(context.world.chat())
    run(context, asyncio.shield(context.message))


@when("Hermes sends a message without waiting")
def message_no_wait(context):
    context.message = context.loop.create_task(context.world.chat())
    let_time_pass(context)


@when("Hermes hangs up")
def hang_up(context):
    context.message.cancel()
    let_time_pass(context)


@then("Hermes gets a reply")
def got_reply(context):
    run(context, context.message)


@then("Hermes is still waiting")
def still_waiting(context):
    assert not context.message.done()


@then("the model is still loaded")
def still_loaded(context):
    assert not context.jobs[-1].done()
    assert context.world.engine.loaded


@then("ComfyUI gets the card")
def got_card(context):
    run(context, asyncio.gather(*context.jobs))


@then("the conversation was restored")
def restored(context):
    assert context.world.engine.did("restore") == 1


@then("the conversation was not saved")
def not_saved(context):
    assert context.world.engine.did("save") == 0
    assert context.world.saved_files() == []


@then("no saved conversation is left behind")
def nothing_left(context):
    assert context.world.saved_files() == []


@then("{count:Count} saved conversation exists")
def files_exist(context, count):
    assert len(context.world.saved_files()) == count
    assert "warden-strata-1.bin" not in context.world.saved_files()


@then("the model was unloaded {count:Count} time")
def unloaded(context, count):
    assert context.world.engine.did("unload") == count


@then("the model was loaded {count:Count} time")
@then("the model was loaded {count:Count} times")
def loaded(context, count):
    assert context.world.engine.did("load") == count


@then("the work ran in this order: {order}")
def ran_in_order(context, order):
    run(context, asyncio.gather(*context.jobs))
    assert context.world.order == order.split(", ")


@given("Ollama shares the card too")
def ollama_too(context):
    assert not context.world.ollama.loaded


@when("Ollama answers a message")
def ollama_answers(context):
    run(context, context.world.ask_ollama())


@when("Ollama is asked without waiting")
def ollama_asked(context):
    context.jobs.append(context.loop.create_task(context.world.ask_ollama()))
    let_time_pass(context)


@then("only {name} is on the card")
def only_one(context, name):
    loaded = {"Strata": context.world.engine.loaded, "Ollama": context.world.ollama.loaded}
    assert [engine for engine, there in loaded.items() if there] == [name]
