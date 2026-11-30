"""The `ship` command line, built on Typer.

The command set mirrors PHP Ship: init, up, down, exec, shell, logs, db,
config:test, build and release, plus proxies (npm, uv, and each framework
adapter's console commands such as Django's `manage`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Annotated, Any, NoReturn, cast
from uuid import uuid4

import typer
from typer.core import TyperGroup

from . import __version__, terminal
from .build_environment import build_problems
from .capabilities import release_description, required_setting_problems, setup_advice
from .compose import (
    adapter_problems,
    build_compose,
    compose_path,
    current_development_compose_path,
    host_user,
    render,
    resolve_selections,
    selection_problems,
    server_for,
    write_compose,
)
from .config import ConfigError, ShipConfig
from .contracts import ShipEnvironment
from .environment import environment_warnings
from .image_build import build_images, built_stack_prefix, run_pull_args
from .init import InitOptions, ensure_dockerignore, ensure_gitignore, interactive_terminal, run_init
from .layout import docker_directory
from .mutagen import enabled as mutagen_enabled
from .mutagen import start as start_mutagen
from .mutagen import stop as stop_mutagen
from .package_managers import inspect_manager, switch_manager
from .plugins import Registry, console_commands, load_extensions
from .production import credential_problems, read_env
from .release import TAG_PATTERN, assemble_release, destination_for, plan_images, source_metadata
from .runtime import records, status, wait_for_stack
from .stubs import asset_problems, production_stub_problem, published_version, stub_problems, stub_version_warning
from .uv import UV_VERSION

OVERRIDE_FILES = (
    "docker-compose.override.yml", "docker-compose.override.yaml", "compose.override.yml", "compose.override.yaml",
)
PROXY_CONTEXT = {"allow_extra_args": True, "ignore_unknown_options": True, "help_option_names": []}
UV_STATEFUL = {"sync", "run", "pip", "python", "tool", "venv"}
FRONTEND_SETUP = {"add", "ci", "dedupe", "init", "install", "remove", "rm", "uninstall", "up", "update", "upgrade"}

_raw_argv: ContextVar[list[str] | None] = ContextVar("ship_raw_argv", default=None)
_project_root: ContextVar[Path | None] = ContextVar("ship_project_root", default=None)
_verbose_builds: ContextVar[bool] = ContextVar("ship_verbose_builds", default=False)


class ShipHelpGroup(TyperGroup):
    def format_commands(self, ctx: Any, formatter: Any) -> None:
        groups: dict[str, list[tuple[str, str]]] = {
            group: [] for group in ("Project setup", "Development", "Troubleshooting", "Production", "Command-line tools")
        }
        for name in self.list_commands(ctx):
            command = self.get_command(ctx, name)
            if command is None or command.hidden:
                continue
            group = getattr(command, "rich_help_panel", None) or "Other commands"
            summary = command.get_short_help_str(max(20, formatter.width - 24))
            groups.setdefault(group, []).append((terminal.command_name(name), summary))
        for group, rows in groups.items():
            if rows:
                with formatter.section(group):
                    formatter.write_dl(rows)


# Helpers ----------------------------------------------------------------------------------------

def root() -> Path:
    return _project_root.get() or Path.cwd()


def proxy_tail(command: str, count: int) -> list[str]:
    """The raw arguments after a proxy command, untouched by option parsing."""
    argv = _raw_argv.get() or []
    index = 0
    while index < len(argv):
        if argv[index] == "--project-directory":
            index += 2
        elif argv[index].startswith("--project-directory="):
            index += 1
        elif argv[index] in {"-v", "--verbose"}:
            index += 1
        else:
            break
    if index >= len(argv) or argv[index] != command:
        raise ConfigError(f"Could not locate the raw arguments of `ship {command}`.")
    return argv[index + count:]


def fail(message: str) -> NoReturn:
    raise ConfigError(message)


def require_docker() -> None:
    if shutil.which("docker") is None:
        fail("Docker is required for this command; install Docker Desktop or Docker Engine with Compose v2.")


def override_file(project: Path) -> Path | None:
    return next((project / name for name in OVERRIDE_FILES if (project / name).is_file()), None)


def compose_prefix(project: Path, config: ShipConfig, *, regenerate: bool = False) -> list[str]:
    """The `docker compose` prefix every development command shares, with the override file applied."""
    active = current_development_compose_path(project)
    if not regenerate and active != compose_path(project):
        return _compose_args(project, active)
    return _compose_args(project, write_compose(config, project))


def _compose_args(project: Path, path: Path) -> list[str]:
    require_docker()
    prefix = ["docker", "compose", "--project-directory", str(project), "-f", str(path)]
    override = override_file(project)
    if override is not None:
        prefix += ["-f", str(override)]
    return prefix


def existing_compose_prefix(project: Path) -> list[str]:
    path = current_development_compose_path(project)
    if not path.is_file():
        fail("The development Compose file is missing; run `ship up` first.")
    return _compose_args(project, path)


def service_running(project: Path, service: str) -> bool:
    if not current_development_compose_path(project).is_file():
        return False
    command = existing_compose_prefix(project) + ["ps", "--services", "--status", "running"]
    result = subprocess.run(command, cwd=project, capture_output=True, text=True, check=False)
    if result.returncode:
        fail(f"Could not inspect the development stack: {result.stderr.strip()}")
    return service in result.stdout.splitlines()


@contextmanager
def temporary_compose(project: Path, config: ShipConfig) -> Iterator[list[str]]:
    problems = stub_problems(project, config)
    if problems:
        fail(" ".join(problems))
    model = build_compose(config, project, direct_bind=True)
    with TemporaryDirectory(prefix="ship-setup-") as directory:
        path = Path(directory) / "compose.json"
        path.write_text(render(model), encoding="utf-8")
        yield _compose_args(project, path)


def _split_run_args(arguments: list[str]) -> tuple[list[str], list[str]]:
    environment = []
    while arguments and (arguments[0] in ("-e", "--env") or arguments[0].startswith("--env=")):
        option, *arguments = arguments
        if option.startswith("--env="):
            value = option.split("=", 1)[1]
        elif arguments:
            value, *arguments = arguments
        else:
            fail("ship run --env expects NAME=value before the command.")
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", value):
            fail("ship run --env expects NAME=value before the command.")
        environment += ["--env", value]
    if arguments[:1] == ["--"]:
        arguments = arguments[1:]
    if not arguments or not arguments[0] or arguments[0].startswith("-"):
        fail("Usage: ship run [--env NAME=value] [--] COMMAND [ARGS...].")
    return environment, arguments


def development_run(project: Path, config: ShipConfig, service: str, command: list[str], environment: list[str]) -> int:
    with temporary_compose(project, config) as prefix:
        code = _build_development_service(prefix, project, service)
        if code:
            return code
        name = f"ship-run-{uuid4().hex}"
        user = host_user(replace(config, host_user=True), direct_bind=True) if service == config.app_service else None
        identity = ["--user", user, "--env", "HOME=/tmp"] if user else []
        terminal = [] if interactive_terminal() else ["-T"]
        arguments = ["run", "--rm", "--no-deps", *run_pull_args(prefix, project, service), "--name", name,
                     "--entrypoint", "/bin/sh", *terminal, *identity, *environment]
        result = None
        try:
            result = run(prefix + arguments + [service, "-c", 'exec "$@"', "ship-run", *command], project)
            return result
        finally:
            if result != 0:
                _remove_setup_container(project, name)


def _build_development_service(prefix: list[str], project: Path, service: str) -> int:
    return build_images(prefix + ["--progress", "plain", "build", service], project,
                        f"Building the development image for {service}…", verbose=_verbose_builds.get())


def _remove_setup_container(project: Path, name: str) -> None:
    try:
        subprocess.run(["docker", "rm", "--force", "--volumes", name], cwd=project,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    except OSError:
        pass


@contextmanager
def frontend_setup_session(project: Path, config: ShipConfig, service: str) -> Iterator[Callable[[list[str]], int]]:
    if service_running(project, service):
        prefix = existing_compose_prefix(project)
        yield lambda arguments: run(prefix + ["exec", "-T", service, *arguments], project)
        return
    with temporary_compose(project, config) as prefix:
        code = _build_development_service(prefix, project, service)
        if code:
            raise typer.Exit(code)
        name = f"ship-run-{uuid4().hex}"
        try:
            code = run(prefix + ["run", "--detach", "--rm", "--no-deps", *run_pull_args(prefix, project, service),
                                 "--name", name, "--entrypoint", "sleep", service, "infinity"], project)
            if code:
                raise typer.Exit(code)
            yield lambda arguments: run(["docker", "exec", name, *arguments], project)
        finally:
            _remove_setup_container(project, name)


def application_argv(config: ShipConfig, service: str, arguments: list[str]) -> list[str]:
    # Exec does not invoke Docker ENTRYPOINT; prepare the same service credentials as startup.
    managed = set(config.services.values()) | {entry.service for entry in config.additional_services}
    if service == config.app_service and managed & {"mongodb", "rabbitmq"}:
        return ["python", "/usr/local/bin/ship-app-entrypoint.py", *arguments]
    return arguments


def tty_flags() -> list[str]:
    # Without a terminal (CI, piped input) `docker compose exec` must not allocate one.
    return [] if sys.stdin.isatty() else ["-T"]


def run(command: list[str], project: Path) -> int:
    return subprocess.run(command, cwd=project, check=False).returncode


def execute(action: Callable[[], int]) -> int:
    try:
        return action()
    except (ConfigError, OSError) as exc:
        terminal.error(str(exc))
        return 1


def read_config(project: Path) -> ShipConfig:
    return ShipConfig.read(project)


# Checks shared by config:test, doctor, up, build and release -------------------------------------

def config_problems(project: Path, *, production: bool = True) -> list[str]:
    """Every independent problem with ship.json, Docker files and both Compose models, in one pass.

    ``production=False`` skips the production model, for development-only diagnostics.
    """
    config, problems = ShipConfig.inspect(project)
    problems = list(problems)
    problems.extend(stub_problems(project, config))
    if config is None:
        return problems
    try:
        registry = load_extensions(config)
    except ConfigError as exc:
        return [*problems, str(exc)]
    problems.extend(adapter_problems(config, project, registry))
    if not problems:
        try:
            server_for(config, project, registry)
        except ConfigError as exc:
            problems.append(str(exc))
    problems.extend(selection_problems(config, registry))
    try:
        console_commands(registry.adapter(config))
    except ConfigError as exc:
        problems.append(str(exc))
    if not problems:
        for model_production in ((False, True) if production else (False,)):
            try:
                model = build_compose(config, project, production=model_production, registry=registry)
            except ConfigError as exc:
                problems.append(f"{'Production' if model_production else 'Development'} Compose model: {exc}")
                continue
            if model_production:
                problems.extend(credential_problems(model, project))
                problems.extend(required_setting_problems(release_description(registry.adapter(config), config, project), project))
    problems.extend(asset_problems(project, config))
    problems.extend(build_problems(config, project))
    return list(dict.fromkeys(problems))


# Production -------------------------------------------------------------------------------------

def build_production(project: Path, config: ShipConfig, tag: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    problem = production_stub_problem(project)
    if problem:
        fail(problem)
    problems = stub_problems(project, config)
    model = build_compose(config, project, production=True)
    problems += credential_problems(model, project) + asset_problems(project, config) + build_problems(config, project)
    problems += required_setting_problems(release_description(load_extensions(config).adapter(config), config, project), project)
    if problems:
        fail(" ".join(problems))
    require_docker()
    ensure_dockerignore(project)
    ensure_gitignore(project)
    planned, images = plan_images(model, tag)
    path = write_compose(config, project, production=True, model=planned)
    env_file = project / ".env.production"
    # The override file is deliberately not applied: a dev-only override has no business
    # reaching a production image.
    prefix = ["docker", "compose", "--project-directory", str(project)]
    if env_file.is_file():
        prefix += ["--env-file", str(env_file)]
    command = prefix + ["-f", str(path), "--progress", "plain", "build", *(image["owner"] for image in images)]
    environment = {**os.environ, **read_env(env_file)}
    code = build_images(command, project, f"Building production images for {config.name or project.name}…",
                        verbose=_verbose_builds.get(), env=environment)
    if code != 0:
        terminal.error("Building the production images failed. See the Docker output above.")
        raise typer.Exit(code)
    return planned, images


# Commands ---------------------------------------------------------------------------------------

def version_callback(value: bool) -> None:
    if value:
        typer.echo(f"ship (python-ship) {__version__}")
        raise typer.Exit()


def create_app(adapter_commands: dict[str, list[str]] | None = None) -> typer.Typer:
    app = typer.Typer(
        cls=ShipHelpGroup,
        help="Docker development environments and portable releases for Python web apps.",
        no_args_is_help=True,
        add_completion=True,
        rich_markup_mode=None,
        pretty_exceptions_enable=False,
    )

    @app.callback()
    def main_options(
        project_directory: Annotated[Path | None, typer.Option(
            "--project-directory", help="Run against the project in this directory instead of the current one.",
        )] = None,
        version: Annotated[bool, typer.Option(
            "--version", "-V", callback=version_callback, is_eager=True, help="Show the python-ship version and exit.",
        )] = False,
        verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Stream image build output.")] = False,
    ) -> None:
        if project_directory is not None:
            _project_root.set(project_directory.resolve())
        _verbose_builds.set(verbose)

    @app.command("init", rich_help_panel="Project setup")
    def init_command(
        name: Annotated[str | None, typer.Option("--name", help="Stable application and release identity.")] = None,
        additional_service: Annotated[list[str] | None, typer.Option("--additional-service", help="GROUP=PROVIDER:NAME; repeatable.")] = None,
        remove_instance: Annotated[list[str] | None, typer.Option("--remove-instance")] = None,
        process: Annotated[list[str] | None, typer.Option("--process", help="NAME=COMMAND or NAME=JSON; repeatable.")] = None,
        remove_process: Annotated[list[str] | None, typer.Option("--remove-process")] = None,
        network: Annotated[list[str] | None, typer.Option("--network", help="External network; repeatable.")] = None,
        no_network: Annotated[bool, typer.Option("--no-network")] = False,
        deploy_command: Annotated[list[str] | None, typer.Option("--deploy-command")] = None,
        broadcasting: Annotated[str | None, typer.Option(help="Real-time server (centrifugo or mercure), or none.")] = None,
        app_target: Annotated[str | None, typer.Option("--app", help="App import target, such as main:app.")] = None,
        framework: Annotated[str | None, typer.Option(help="Framework adapter: generic, django, fastapi, flask, or an extension.")] = None,
        server: Annotated[str | None, typer.Option(help="Web server: uvicorn, hypercorn, granian (ASGI); gunicorn, granian (WSGI); or an extension. Defaults to the one recommended for the app.")] = None,
        node_version: Annotated[str | None, typer.Option("--node", help="Frontend Node branch: 22, 24 or 26.")] = None,
        python_version: Annotated[str | None, typer.Option("--python", help="Python branch for the image, such as 3.13.")] = None,
        database: Annotated[str | None, typer.Option(help="Database service, or none.")] = None,
        cache: Annotated[str | None, typer.Option(help="Cache service, or none.")] = None,
        storage: Annotated[str | None, typer.Option(help="Object storage service, or none.")] = None,
        search: Annotated[str | None, typer.Option(help="Search service, or none.")] = None,
        mail: Annotated[str | None, typer.Option(help="Mail capture service, or none.")] = None,
        testing: Annotated[str | None, typer.Option(help="Browser testing service, or none.")] = None,
        frontend: Annotated[str | None, typer.Option(help="Frontend tooling service, or none.")] = None,
        broker: Annotated[str | None, typer.Option(help="Message broker service (rabbitmq), or none.")] = None,
        tasks: Annotated[str | None, typer.Option(help="Background task queue (celery), or none.")] = None,
        silo_image: Annotated[str | None, typer.Option("--silo-image", help="Silo image: standard or distroless.")] = None,
        node_assets: Annotated[bool | None, typer.Option("--node-assets/--no-node-assets", help="Build npm assets into the production image.")] = None,
        force: Annotated[bool, typer.Option("--force", help="Republish the project Dockerfile, replacing local edits.")] = False,
        no_interaction: Annotated[bool, typer.Option("--no-interaction", "-n", help="Don't prompt; use options, the existing ship.json and detection.")] = False,
    ) -> int:
        """Pick services, write ship.json and publish the project Docker files."""
        options = InitOptions(
            name=name, node=node_version, additional=additional_service, remove_instances=remove_instance, process_options=process,
            remove_processes=remove_process, networks=network, clear_networks=no_network, deploy=deploy_command,
            app=app_target, framework=framework, server=server, python=python_version,
            selections={"broadcasting": broadcasting, "database": database, "cache": cache, "broker": broker, "tasks": tasks,
                        "storage": storage, "search": search,
                        "mail": mail, "testing": testing, "frontend": frontend},
            silo_image=silo_image, node_assets=node_assets, force=force,
            interactive=not no_interaction and not os.environ.get("CI"),
        )
        return execute(lambda: run_init(root(), options))

    @app.command("up", rich_help_panel="Development")
    def up_command() -> int:
        """Generate the development Compose file and start the stack."""
        return execute(up)

    @app.command("down", rich_help_panel="Development")
    def down_command(
        volumes: Annotated[bool, typer.Option("--volumes", "-v", help="Also delete named volumes (database and storage data).")] = False,
    ) -> int:
        """Stop and remove the development stack."""
        def action() -> int:
            project = root()
            config = read_config(project)
            prefix = compose_prefix(project, config)
            stop_mutagen(project, required=mutagen_enabled())
            return run(prefix + ["down", *(["--volumes"] if volumes else [])], project)
        return execute(action)

    @app.command("ps", context_settings=PROXY_CONTEXT, rich_help_panel="Development")
    def ps_command(ctx: typer.Context) -> int:
        """Show development containers and published ports. Compose filters pass through."""
        return execute(lambda: run(existing_compose_prefix(root()) + ["ps", "--all", *proxy_tail("ps", 1)], root()))

    @app.command("run", context_settings=PROXY_CONTEXT, rich_help_panel="Development",
                 options_metavar="[--env NAME=value] [--] COMMAND [ARGS]...")
    def run_command(ctx: typer.Context) -> int:
        """Run COMMAND in a disposable development app container, with optional --env NAME=value before COMMAND."""
        def action() -> int:
            environment, command = _split_run_args(proxy_tail("run", 1))
            project = root()
            config = read_config(project)
            service = config.app_service
            if command[0] in ("npm", "pnpm", "yarn"):
                service = frontend_service(config, project, command[0])
            return development_run(project, config, service, command, environment)
        return execute(action)

    @app.command("exec", context_settings=PROXY_CONTEXT, rich_help_panel="Development")
    def exec_command(ctx: typer.Context, service: Annotated[str, typer.Argument(help="Compose service name.")]) -> int:
        """Run a command in a running service; every following argument is passed through."""
        def action() -> int:
            arguments = proxy_tail("exec", 2)
            if not arguments:
                fail("ship exec requires a command after the service name, such as `ship exec app python -V`.")
            project = root()
            config = read_config(project)
            prefix = compose_prefix(project, config)
            return run(prefix + ["exec", *tty_flags(), service, *application_argv(config, service, arguments)], project)
        return execute(action)

    @app.command("shell", rich_help_panel="Development")
    def shell_command(service: Annotated[str | None, typer.Argument(help="Compose service name; defaults to the app.")] = None) -> int:
        """Open an interactive shell (sh) in a running service."""
        def action() -> int:
            project = root()
            config = read_config(project)
            prefix = compose_prefix(project, config)
            return run(prefix + ["exec", *tty_flags(), service or config.app_service, *application_argv(config, service or config.app_service, ["sh"])], project)
        return execute(action)

    @app.command("logs", rich_help_panel="Development")
    def logs_command(
        service: Annotated[str | None, typer.Argument(help="Compose service name; all services when omitted.")] = None,
        follow: Annotated[bool, typer.Option("--follow", "-f", help="Stream new log output.")] = False,
    ) -> int:
        """Show container logs."""
        def action() -> int:
            project = root()
            prefix = compose_prefix(project, read_config(project))
            return run(prefix + ["logs", *(["--follow"] if follow else []), *([service] if service else [])], project)
        return execute(action)

    @app.command("db", rich_help_panel="Development")
    def db_command(instance: Annotated[str | None, typer.Argument(help="Name of an additionalServices database; the default database when omitted.")] = None) -> int:
        """Open a database's interactive client, using credentials from its own container."""
        return execute(lambda: database_shell(instance))

    @app.command("config:test", hidden=True)
    @app.command("check", rich_help_panel="Troubleshooting", short_help="[config:test] Validate settings without Docker.")
    def config_test_command() -> int:
        """Validate settings and Compose models without Docker (alias: config:test)."""
        def action() -> int:
            terminal.heading("Ship configuration check")
            project = root()
            problems = config_problems(project)
            if problems:
                terminal.diagnostics("Problems", problems)
                terminal.error(f"{len(problems)} problem{'s' if len(problems) != 1 else ''} found.")
                return 1
            warnings = environment_warnings(read_config(project), project)
            warning = stub_version_warning(project)
            if warning:
                warnings.append(warning)
            terminal.diagnostics("Warnings", warnings, color=typer.colors.YELLOW)
            terminal.success("ship.json, Docker files and both Compose models are valid.")
            return 0
        return execute(action)

    @app.command("build", rich_help_panel="Production")
    def build_command() -> int:
        """Build every project-owned production image, tagged locally."""
        def action() -> int:
            project = root()
            _, images = build_production(project, read_config(project), "local")
            terminal.table("Production images built", ("Image", "Services"),
                           [(image["image"], ", ".join(image["services"])) for image in images])
            return 0
        return execute(action)

    @app.command("release", rich_help_panel="Production")
    def release_command(
        tag: Annotated[str | None, typer.Option("--tag", help="Release tag, such as 1.2.0.")] = None,
        force: Annotated[bool, typer.Option("--force", help="Explicitly replace an existing release.")] = False,
        no_env: Annotated[bool, typer.Option("--no-env", help="Leave production settings out of the artifact.")] = False,
    ) -> int:
        """Build the production images and assemble the portable release in dist/ship/<tag>/."""
        def action() -> int:
            chosen = tag
            if chosen is None:
                if not sys.stdin.isatty():
                    fail("ship release requires --tag when it isn't run from a terminal.")
                chosen = str(typer.prompt("Release tag")).strip()
            if not re.fullmatch(TAG_PATTERN, chosen):
                fail("Invalid release tag; use letters, digits, _, . or -, starting with a letter, digit or _.")
            project = root()
            config = read_config(project)
            destination_for(project, chosen, force)
            if not config.name:
                fail("Release requires an explicit stable name in ship.json; run ship init --name NAME.")
            source = source_metadata(project)
            model, _ = build_production(project, config, chosen)
            destination = assemble_release(project, config, model, chosen, force=force, no_env=no_env, source=source)
            terminal.success(f"Release ready at {destination}")
            return 0
        return execute(action)

    @app.command("doctor", rich_help_panel="Troubleshooting")
    def doctor_command() -> int:
        """Report versions, stub freshness and the state and health of every container."""
        return execute(doctor)

    def frontend_proxy(tool: str) -> int:
        project = root()
        config = read_config(project)
        service = frontend_service(config, project, tool)
        arguments = proxy_tail(tool, 1)
        if arguments and arguments[0] in FRONTEND_SETUP and not service_running(project, service):
            return development_run(project, config, service, [tool, *arguments], [])
        return run(compose_prefix(project, config) + ["exec", *tty_flags(), service, tool, *arguments], project)

    @app.command("npm", context_settings=PROXY_CONTEXT, rich_help_panel="Development", help="Run npm with the project’s Node service.")
    def npm_command(ctx: typer.Context) -> int:
        return execute(lambda: frontend_proxy("npm"))

    @app.command("pnpm", context_settings=PROXY_CONTEXT, rich_help_panel="Development", help="Run pnpm with the project’s Node service.")
    def pnpm_command(ctx: typer.Context) -> int:
        return execute(lambda: frontend_proxy("pnpm"))

    @app.command("yarn", context_settings=PROXY_CONTEXT, rich_help_panel="Development", help="Run Yarn with the project’s Node service.")
    def yarn_command(ctx: typer.Context) -> int:
        return execute(lambda: frontend_proxy("yarn"))

    @app.command("package-manager", rich_help_panel="Project setup", help="Switch the frontend package manager and reinstall dependencies.")
    def package_manager_command(
        tool: Annotated[str, typer.Argument(help="npm, pnpm or yarn, optionally @EXACT_VERSION.")],
        yes: Annotated[bool, typer.Option("--yes", "-y", help="Confirm lockfile and dependency replacement.")] = False,
    ) -> int:
        def action() -> int:
            project = root()
            config = read_config(project)
            if config.services.get("frontend") != "node":
                fail("Select the Node frontend service before switching package managers.")
            if not (project / "package.json").is_file():
                fail("Create package.json before switching package managers.")
            if not yes and (not interactive_terminal() or not typer.confirm("Replace frontend lockfiles and reinstall dependencies?", default=False)):
                fail("Switch cancelled; pass --yes to confirm in automation.")
            node = config.service_names.get("node", "node")
            with frontend_setup_session(project, config, node) as run_on_node:
                switch_manager(project, tool, run_on_node)
            # Only the generated frontend image changes; preserve the application Dockerfile.
            from .package_managers import node_dockerfile
            (docker_directory(project) / "node/Dockerfile").write_text(node_dockerfile(project, config.node))
            terminal.success("Package manager updated. Review the lockfile, then run `ship up` to rebuild the frontend container.")
            return 0
        return execute(action)

    @app.command("test", context_settings=PROXY_CONTEXT, rich_help_panel="Development", help="Run the selected browser testing workflow.")
    def test_command(ctx: typer.Context) -> int:
        def action() -> int:
            project = root()
            config = read_config(project)
            registry = load_extensions(config)
            selected = next((item for item in resolve_selections(config, registry) if item.group == "testing" and item.instance_name is None), None)
            if selected is None:
                fail("Select a browser testing service first.")
            arguments = proxy_tail("test", 1)
            if arguments[:1] == ["--"]:
                arguments = arguments[1:]
            prefix = compose_prefix(project, config)
            if selected.service.key == "cypress":
                code = build_images(prefix + ["--progress", "plain", "build", selected.service_name], project,
                                    f"Building the Cypress image for {config.name or project.name}…", verbose=_verbose_builds.get())
                if code != 0:
                    return code
                return run(prefix + ["run", *run_pull_args(prefix, project, selected.service_name), "--rm", "--no-deps", *tty_flags(), "--entrypoint", "sh", selected.service_name,
                    "-c", 'set -eu; mkdir -p /e2e/node_modules; if [ ! -e /e2e/node_modules/cypress ]; then ln -s /usr/local/lib/node_modules/cypress /e2e/node_modules/cypress; fi; exec cypress run "$@"', "ship-cypress", *arguments], project)
            return run(prefix + ["exec", *tty_flags(), config.app_service, *application_argv(config, config.app_service, ["python", "-m", "pytest", *arguments])], project)
        return execute(action)

    @app.command("uv", context_settings=PROXY_CONTEXT, rich_help_panel="Development")
    def uv_command(ctx: typer.Context) -> int:
        """Run uv dependency commands (add, remove, lock, tree, ...) in a temporary container."""
        return execute(lambda: uv(proxy_tail("uv", 1)))

    @app.command("help", rich_help_panel="Command-line tools")
    def help_command(ctx: typer.Context, command: Annotated[str | None, typer.Argument(help="Command name.")] = None) -> int:
        """List all commands or show help for one command."""
        parent = ctx.find_root()
        if command is None:
            typer.echo(parent.get_help())
            return 0
        selected = cast(TyperGroup, parent.command).get_command(parent, command)
        if selected is None:
            terminal.error(f"No such command {command!r}.")
            return 2
        with selected.make_context(command, [], parent=parent, resilient_parsing=True) as child:
            typer.echo(selected.get_help(child))
        return 0

    for name, command_prefix in (adapter_commands or {}).items():
        app.command(name, context_settings=PROXY_CONTEXT, rich_help_panel="Development",
                    help=f"Run `{' '.join(command_prefix)}` in the app container; arguments pass through.")(
            _adapter_command(name, command_prefix)
        )
    return app


def frontend_service(config: ShipConfig, project: Path, tool: str) -> str:
    nodes = [item for item in resolve_selections(config, load_extensions(config)) if item.service.key == "node"]
    if len(nodes) != 1:
        fail(f"ship {tool} requires the Node frontend service; select it with ship init --frontend node.")
    manager = inspect_manager(project)
    if manager.name != tool:
        fail(f"This project uses {manager.name}; use ship {manager.name} or ship package-manager.")
    return nodes[0].service_name


def _adapter_command(name: str, command_prefix: list[str]) -> Callable[[typer.Context], int]:
    def command(ctx: typer.Context) -> int:
        def action() -> int:
            project = root()
            config = read_config(project)
            prefix = compose_prefix(project, config)
            return run(prefix + ["exec", *tty_flags(), config.app_service, *application_argv(config, config.app_service, [*command_prefix, *proxy_tail(name, 1)])], project)
        return execute(action)
    command.__name__ = f"{name}_command"
    return command


def up() -> int:
    project = root()
    config = read_config(project)
    problems = stub_problems(project, config)
    if problems:
        fail(" ".join(problems))
    warning = stub_version_warning(project)
    if warning:
        terminal.warning(warning)
    for item in setup_advice(config, project):
        if item.before_up:
            terminal.warning(item.message)
    prefix = compose_prefix(project, config, regenerate=True)
    # A session left by an earlier container must go before Compose recreates it.
    stop_mutagen(project, required=mutagen_enabled())
    code = build_images(prefix + ["--progress", "plain", "build"], project,
                        f"Building development images for {config.name or project.name}…", verbose=_verbose_builds.get())
    if code != 0:
        return code
    with built_stack_prefix(prefix, project) as startup:
        code = run(startup + ["up", "--no-build", "--detach"], project)
    if code != 0:
        return code
    model = build_compose(config, project)
    if mutagen_enabled():
        try:
            start_mutagen(prefix, project, tuple(model["x-ship"]["sync_services"]))
        except ConfigError:
            run(prefix + ["down"], project)
            raise
    port = wait_for_stack(prefix, {name for name, service in model["services"].items() if not service.get("profiles")},
                          config.app_service, require_port=app_port_expected(config))
    terminal.success(f"The stack is running: http://127.0.0.1:{port}" if port else
                     "The stack is running. The app is available on the Docker network.")
    return 0


def database_shell(instance: str | None) -> int:
    project = root()
    config = read_config(project)
    registry = load_extensions(config)
    databases = [item for item in resolve_selections(config, registry) if item.group == "database"]
    if not databases:
        fail("No database is selected; add one with `ship init --database postgres` (or mysql).")
    if instance is None:
        chosen = next((item for item in databases if item.instance_name is None), None)
        if chosen is None:
            names = ", ".join(str(item.instance_name) for item in databases)
            fail(f"No default database is selected; name one of the additional instances: {names}.")
    else:
        chosen = next((item for item in databases if item.instance_name == instance), None)
        if chosen is None:
            names = ", ".join(str(item.instance_name) for item in databases if item.instance_name) or "none"
            fail(f"No database instance named {instance!r}; additional database instances: {names}.")
    assert chosen is not None
    shell = getattr(chosen.service, "database_shell", None)
    if shell is None:
        fail(f"The {chosen.service.key!r} service doesn't provide a database shell.")
    command = shell(chosen.context(config, project, ShipEnvironment.DEVELOPMENT))
    prefix = compose_prefix(project, config)
    return run(prefix + ["exec", *tty_flags(), chosen.service_name, *command], project)


def uv(arguments: list[str]) -> int:
    project = root()
    config = read_config(project)
    if not arguments:
        fail("ship uv requires uv arguments, such as `ship uv add httpx` or `ship uv lock`.")
    if arguments[0] in UV_STATEFUL:
        fail(
            f"`uv {arguments[0]}` would change an environment that disappears with the temporary container. "
            "Run `ship up` to install dependencies into the app image, or `ship exec app ...` to run app commands."
        )
    require_docker()
    python = ".".join(config.python.split(".")[:2])
    image = f"ghcr.io/astral-sh/uv:{UV_VERSION}-python{python}-trixie-slim"
    command = [
        "docker", "run", "--rm", "--interactive",
        "--volume", f"{project.resolve()}:/app", "--workdir", "/app",
        "--env", "HOME=/tmp", "--env", "UV_CACHE_DIR=/tmp/ship-uv-cache",
        "--env", "UV_PROJECT_ENVIRONMENT=/tmp/ship-uv-venv",
        "--env", "UV_NO_SYNC=1", "--env", f"UV_PYTHON=python{python}",
    ]
    if sys.platform.startswith("linux") and hasattr(os, "getuid"):
        command += ["--user", f"{os.getuid()}:{os.getgid()}"]
    if sys.stdin.isatty() and sys.stdout.isatty():
        command.append("--tty")
    return run(command + [image, "uv", *arguments], project)


def app_port_expected(config: ShipConfig) -> bool:
    return config.port_publishing is None or f"{config.app_service}:8000" in config.port_publishing["development"]


def doctor() -> int:
    terminal.heading("Ship doctor")
    project = root()
    problems = config_problems(project, production=False)
    if problems:
        terminal.diagnostics("Configuration problems", problems)
        return 1
    config = read_config(project)
    model = build_compose(config, project)
    terminal.table("Project", ("Setting", "Value"), [
        ("Name", model["name"]),
        ("Python", config.python),
        ("Node.js", config.node),
        ("Framework", config.framework),
        ("Server", server_for(config, project).key),
        ("Ship", f"python-ship {__version__}"),
        ("Published stubs", published_version(project) or "Unknown"),
    ])
    warning = stub_version_warning(project)
    if warning:
        terminal.warning(warning)
    prefix = existing_compose_prefix(project)
    result = subprocess.run(prefix + ["ps", "--all", "--format", "json"], cwd=project, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        fail(f"Could not inspect Docker Compose: {result.stderr.strip()}. Check that Docker is running.")
    found = records(result.stdout)
    fatal, pending, port = status(found, {name for name, service in model["services"].items() if not service.get("profiles")},
                                  config.app_service, require_port=app_port_expected(config))
    rows = []
    for name, service in model["services"].items():
        record = found.get(name, {})
        source = record.get("Image") or service.get("image")
        if not source:
            source = service.get("build", {}).get("dockerfile", "Built from a Dockerfile")
        ports = [
            f"{binding.get('URL') or '*'}:{binding['PublishedPort']} → {binding.get('TargetPort')}/{binding.get('Protocol', 'tcp')}"
            for binding in record.get("Publishers") or [] if binding.get("PublishedPort")
        ]
        rows.append((name, record.get("State") or "missing", record.get("Health") or "—", source, ", ".join(ports) or "—"))
    terminal.table("Development services", ("Service", "State", "Health", "Image or build source", "Published ports"), rows)
    if fatal or pending:
        terminal.diagnostics("Needs attention", [*fatal, *pending])
        terminal.note("Run `ship logs SERVICE` for details, then `ship up` to rebuild or restart the stack.", err=True)
        return 1
    terminal.success(f"Every service is running. App URL: http://127.0.0.1:{port}" if port else
                     "Every service is running. The app is available on the Docker network.")
    return 0


# Entry point ------------------------------------------------------------------------------------

def _root_from_argv(argv: list[str]) -> Path:
    for index, argument in enumerate(argv):
        if argument == "--project-directory" and index + 1 < len(argv):
            return Path(argv[index + 1]).resolve()
        if argument.startswith("--project-directory="):
            return Path(argument.split("=", 1)[1]).resolve()
        if not argument.startswith("-"):
            break
    return Path.cwd()


def discover_adapter_commands(project: Path) -> dict[str, list[str]]:
    """The selected adapter's console commands, registered like PHP Ship's artisan/console.

    A project whose ship.json can't be read yet simply gets no extra commands;
    `ship config:test` reports why.
    """
    if not (project / "ship.json").is_file():
        return {}
    try:
        config = ShipConfig.read(project)
        registry: Registry = load_extensions(config)
        return console_commands(registry.adapter(config))
    except (ConfigError, OSError):
        return {}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    token = _raw_argv.set(argv)
    root_token = _project_root.set(None)
    verbose_token = _verbose_builds.set(False)
    # Typer detects the shell from the parent process; accept an explicit one for scripts.
    explicit_completion = argv[:1] == ["--show-completion"] and len(argv) > 1 and argv[1] in {
        "bash", "zsh", "fish", "powershell", "pwsh",
    }
    previous = os.environ.get("_TYPER_COMPLETE_TEST_DISABLE_SHELL_DETECTION")
    if explicit_completion:
        os.environ["_TYPER_COMPLETE_TEST_DISABLE_SHELL_DETECTION"] = "1"
    try:
        app = create_app(discover_adapter_commands(_root_from_argv(argv)))
        # A bare `ship` lists the commands and succeeds, like PHP Ship.
        result = app(args=argv or ["--help"], prog_name="ship", standalone_mode=False)
        return result if isinstance(result, int) else 0
    except KeyboardInterrupt:
        typer.echo("\nInterrupted.", err=True)
        return 130
    except Exception as exc:
        # Typer's (and, before 0.28, Click's) usage errors, Exit and Abort. Matched by shape
        # because Typer 0.28+ vendors Click privately.
        if type(exc).__name__ == "Abort":
            typer.echo("\nAborted.", err=True)
            return 130
        exit_code = getattr(exc, "exit_code", None)
        if isinstance(exit_code, int):
            show = getattr(exc, "show", None)
            if callable(show):
                show()
            return exit_code
        raise
    finally:
        _raw_argv.reset(token)
        _project_root.reset(root_token)
        _verbose_builds.reset(verbose_token)
        if explicit_completion:
            if previous is None:
                os.environ.pop("_TYPER_COMPLETE_TEST_DISABLE_SHELL_DETECTION", None)
            else:
                os.environ["_TYPER_COMPLETE_TEST_DISABLE_SHELL_DETECTION"] = previous

