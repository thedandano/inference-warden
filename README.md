# Inference Warden

Lets a chat model and an image generator share one graphics card by taking turns.

If your card is too small to hold both, starting an image while the chat model is loaded runs out
of memory. Inference Warden moves the chat model off the card, lets the image finish, then brings
the chat back where it left off.

It works with [Strata](https://github.com/Niko1221/Strata) for chat and
[ComfyUI](https://github.com/Comfy-Org/ComfyUI) for images, on Linux with an AMD card.

**North Star:** One engine holds the graphics card at a time, the chat never loses its place, and
the disk is the last resort.

## How the pieces fit

Your chat app talks to the warden instead of Strata. The warden looks just like Strata, so the app
only needs a new address. A small add-on inside ComfyUI asks for the card before each job.

```mermaid
flowchart LR
    app["Chat app<br/>(such as Hermes)"] -->|"chat, port 8090"| warden["Inference Warden"]
    warden -->|"chat, save, unload, load, restore"| strata["Strata<br/>port 8080"]
    comfy["ComfyUI<br/>port 8188"] -->|"add-on: may I have the card?"| warden
    warden -->|"are you finished? free your memory"| comfy
    strata -.->|"one at a time"| card[("Graphics card")]
    comfy -.->|"one at a time"| card
```

## Who goes next

Chat messages and image jobs wait in one line and follow the same rules.

```mermaid
flowchart TD
    done(["Engine A finishes a piece of work"]) --> waiting{"Is engine B waiting?"}
    waiting -->|"No"| next(["A carries on"])
    waiting -->|"Yes"| turn{"Is A out of work, or has<br/>B waited 5 minutes?"}
    turn -->|"No"| next
    turn -->|"Yes"| away["A saves its chat if that is worth it,<br/>then leaves the card"]
    away --> clear["Wait until the card is empty"]
    clear --> back["B loads and restores its chat"]
    back --> works(["B does its work"])
```

- Work that is running is never cut off.
- A queue of images counts as work, so ten images in a row cost one swap, not ten.
- If an app hangs up while it waits, it loses its place. No model is loaded for nobody.
- If the card can't be freed, the work fails with a clear message instead of running out of memory.

## While a message waits

Chat apps give up after a long silence. For streamed replies, the warden sends an empty piece of
reply every 15 seconds, which tells the app that the connection is alive. Such a message can wait
for an hour. A reply that is not streamed can't be nudged, so it waits 14 minutes at most.

## What to expect

Measured on an RX 7800 XT with 16 GB, running Qwen4-35B-A3B:

| Step | Time |
| --- | --- |
| Save the chat and free the card | 3 to 5 seconds |
| Load the model and restore the chat | 25 to 29 seconds |

After a restore, a chat of 20,381 tokens needed only 49 tokens read.

## Going easy on the disk

- Saved chats go to `/dev/shm`, a folder that lives in memory.
- There is never more than one saved chat, and it is deleted after the restore.
- Chats under 20,000 tokens are not saved. Reading them again takes a few seconds.
- If memory is tight, the save is skipped, because Linux could move it to the disk.

Loading the model can still make Linux move other programs' memory to disk. In testing that was
0.7 to 2.6 GB per swap. The log shows the amount each time.

## Install

You need Linux with systemd, an AMD graphics card, [uv](https://docs.astral.sh/uv/), and Strata and
ComfyUI already working.

```bash
uv tool install git+https://github.com/thedandano/inference-warden
inference-warden setup --comfyui ~/ComfyUI    # your ComfyUI folder
```

Setup starts the warden in the background, adds it to ComfyUI, and shows the three steps left:

1. Add `"slot_save_path": "/dev/shm/strata-sessions"` to Strata's run config, then restart Strata.
2. Restart ComfyUI.
3. Change your chat app's address from `http://127.0.0.1:8080/v1` to `http://127.0.0.1:8090/v1`.

To update, run this and restart ComfyUI:

```bash
uv tool upgrade inference-warden
inference-warden setup --comfyui ~/ComfyUI
```

To remove it:

```bash
inference-warden uninstall --comfyui ~/ComfyUI
uv tool uninstall inference-warden
```

## Check on it

```bash
inference-warden status                      # who has the card, and who is waiting
journalctl --user -u inference-warden -f     # watch swaps as they happen
```

## Settings

Put any of these in `~/.config/inference-warden/settings.env`, one `NAME=value` per line, then run
setup again. The full list is in `inference_warden/config.py`.

| Name | Default | What it does |
| --- | --- | --- |
| `WARDEN_PORT` | `8090` | Where chat apps connect |
| `WARDEN_ENGINE_URL` | `http://127.0.0.1:8080` | Where Strata is |
| `WARDEN_COMFY_URL` | `http://127.0.0.1:8188` | Where ComfyUI is |
| `WARDEN_PATIENCE_S` | `300` | Seconds another engine waits before the card must move on |
| `WARDEN_STREAMED_WAIT_S` | `3600` | Longest wait for streamed replies and image jobs |
| `WARDEN_WAIT_S` | `840` | Longest wait for replies that are not streamed |
| `WARDEN_MIN_TOKENS_TO_SAVE` | `20000` | Shorter chats are read again instead of saved |
| `WARDEN_RAM_MARGIN_GB` | `3` | Memory in GB that must stay free after a save |

## Good to know

- An app that talks to Strata directly skips the line, and can load the model during an image job.
- Strata saves only the chat it worked on last. Other chats are read again.
- If the warden is not running, ComfyUI runs its jobs without it and logs a warning.
- One very long job, such as a video, still has to finish before anyone else gets the card.
- The line lives in memory. If the warden restarts, waiting messages have to be sent again.
- NVIDIA cards are not supported yet.
- Ollama and llama.cpp are not supported yet. `inference_warden/coordinator/ports.py` lists what a new engine must do.

## How the code is laid out

Each layer may use only the ones below it. `uv run lint-imports` checks this, and so does CI.

```mermaid
flowchart TD
    app["app<br/>commands, setup, wiring"] --> entrances["entrances<br/>web server"]
    app --> engines["engines<br/>Strata, ComfyUI, this PC"]
    entrances --> coordinator["coordinator<br/>runs each swap from start to finish"]
    engines --> coordinator
    coordinator --> rules["rules<br/>the line, and who goes next"]
```

`comfy_addon` runs inside ComfyUI, so it stands alone.

## Develop

```bash
uv sync
uv run pre-commit install && uv run pre-commit install --hook-type pre-push
./coverage.sh
```

`features/` describes the behaviour in plain English. `tests/` covers failures, timing problems and
the web layer.

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org), such as
`fix: ...` or `feat: ...`. release-please uses them to prepare each release.

## License

[MIT](LICENSE)
