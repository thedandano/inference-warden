"""The inference-warden command."""

import argparse
import sys
from importlib.metadata import version
from pathlib import Path

from inference_warden.app import installer, server
from inference_warden.config import Settings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="inference-warden",
        description="Lets a chat model and ComfyUI share one graphics card by taking turns.",
    )
    parser.add_argument("--version", action="version", version=version("inference-warden"))
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="start the warden and add it to ComfyUI")
    remove = commands.add_parser("uninstall", help="stop the warden and take it out of ComfyUI")
    for command in (setup, remove):
        command.add_argument(
            "--comfyui", type=Path, required=True, metavar="FOLDER", help="your ComfyUI folder"
        )
    commands.add_parser("status", help="show who has the graphics card")
    commands.add_parser("serve", help="run the warden here instead of in the background")
    return parser


def main() -> None:
    args = _parser().parse_args()
    try:
        match args.command:
            case "setup":
                print(installer.setup(args.comfyui, Settings()))
            case "uninstall":
                print(installer.uninstall(args.comfyui))
            case "status":
                print(installer.status(Settings()))
            case "serve":
                server.run()
    except installer.SetupError as e:
        sys.exit(f"inference-warden: {e}")


if __name__ == "__main__":
    main()
