"""The words used in the feature files."""

import asyncio

from behave import given, register_type, then, when

register_type(Count=int)
MOMENT_S = 0.02


def run(context, work):
    return context.loop.run_until_complete(asyncio.wait_for(work, timeout=5))


def let_time_pass(context):
    run(context, asyncio.sleep(MOMENT_S))


async def job(world):
    await world.start_job()
    world.finish_job()


async def hold_reply(world, finish):
    async with world.keeper.chat_turn():
        await finish.wait()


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
    (context.world.dir / "warden-1.bin").write_bytes(b"old")


@given("ComfyUI is in the middle of a job")
def job_running(context):
    run(context, context.world.start_job())


@given("Hermes is in the middle of a reply")
def reply_running(context):
    context.world.settings.reply_timeout_s = 5
    context.finish = asyncio.Event()
    context.reply = context.loop.create_task(hold_reply(context.world, context.finish))
    let_time_pass(context)


@when("ComfyUI runs a job")
def one_job(context):
    run(context, job(context.world))


@when("ComfyUI runs {count:Count} jobs")
def many_jobs(context, count):
    for _ in range(count):
        run(context, job(context.world))


@when("ComfyUI finishes its job")
def finish_job(context):
    context.world.finish_job()


@when("ComfyUI asks for the card without waiting")
def ask_for_card(context):
    context.asking = context.loop.create_task(context.world.start_job())
    let_time_pass(context)


@when("Hermes sends a message")
def message(context):
    context.message = context.loop.create_task(context.world.chat())
    run(context, asyncio.shield(context.message))


@when("Hermes sends a message without waiting")
def message_no_wait(context):
    context.message = context.loop.create_task(context.world.chat())
    let_time_pass(context)


@when("the reply finishes")
def reply_finishes(context):
    context.finish.set()
    run(context, context.reply)


@then("Hermes gets a reply")
def got_reply(context):
    run(context, context.message)


@then("Hermes is still waiting")
def still_waiting(context):
    assert not context.message.done()


@then("the model is still loaded")
def still_loaded(context):
    assert not context.asking.done()
    assert context.world.engine.loaded


@then("ComfyUI gets the card")
def got_card(context):
    run(context, context.asking)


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
    assert "warden-1.bin" not in context.world.saved_files()


@then("the model was unloaded {count:Count} time")
def unloaded(context, count):
    assert context.world.engine.did("unload") == count


@then("the model was loaded {count:Count} time")
@then("the model was loaded {count:Count} times")
def loaded(context, count):
    assert context.world.engine.did("load") == count
