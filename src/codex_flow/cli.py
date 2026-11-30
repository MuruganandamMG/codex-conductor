import argparse
from collections.abc import Sequence
import json
from pathlib import Path

from .config import load_config
from .contracts import canonical_data


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="codex-flow", description="Local Codex orchestration.")
    commands = parser.add_subparsers(dest="command")
    config_command = commands.add_parser("config", help="show the resolved configuration revision")
    config_command.add_argument("--repo", type=Path, default=Path.cwd(), help="repository directory (default: current directory)")
    config_command.add_argument("--project-config", type=Path, help="use this project TOML file for the new revision")
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0

    overrides = {"project_config": args.project_config} if args.project_config else {}
    try:
        config = load_config(args.repo, overrides)
    except ValueError as error:
        config_command.error(str(error))
    settings = canonical_data(config)
    settings["initial_model_processes"] = config.initial_model_processes
    print(json.dumps(settings, indent=2, sort_keys=True))
    return 0
