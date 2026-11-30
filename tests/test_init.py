"""`ship init`: detection, interactive prompts, re-running, published files and uv."""

from contextlib import contextmanager
from dataclasses import replace
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from python_ship import __version__
from python_ship.config import AdditionalService, ConfigError, ShipConfig
from python_ship.init import GITIGNORE, RELEASE_IGNORE_GUARD, ensure_gitignore
from python_ship.services import RedisService
from tests.helpers import FakeEntryPoint, ProjectTestCase, captured, entry_points_for, fake_docker, no_uv_prompt


@contextmanager
def answers(prompts, confirms=(), service_names=(), port_answers=None, write=True):
    """Script the interactive prompts in order."""
    prompts, confirms, service_names = list(prompts), list(confirms), list(service_names)
    def ask(label, *args, **kwargs):
        if label.startswith("Project name") or label.startswith("External networks"):
            return kwargs.get("default", "")
        if label.startswith("Select a real-time server"):
            return "none"
        if label.startswith(("App service name", "Compose service name for")):
            return service_names.pop(0) if service_names else kwargs.get("default", "")
        if label.startswith(("Publish ports in", "Development host port", "Production host port")):
            return (port_answers or {}).get(label.removesuffix(" (:back returns to the previous question)"), kwargs.get("default", ""))
        return prompts.pop(0)
    def confirm(label, *args, **kwargs):
        if label.startswith("Write configuration"):
            return write
        if label.startswith("Add a custom") or label.startswith("Run suggested"):
            return False
        if label.startswith("Add a named service instance") and not confirms:
            return False
        return confirms.pop(0)
    with patch.dict(os.environ, {"CI": ""}), \
            patch("python_ship.cli.interactive_terminal", return_value=True), \
            patch("python_ship.init.typer.prompt", side_effect=ask) as prompt, \
            patch("python_ship.init.typer.confirm", side_effect=confirm):
        yield prompt
    if prompts or confirms or service_names:
        raise AssertionError(f"Unused answers: {prompts} {confirms} {service_names}")


class NonInteractiveInitTests(ProjectTestCase):
    def test_suggests_missing_clients_for_primary_and_named_services(self):
        (self.root / "requirements.txt").write_text("-r shared.txt\n")
        (self.root / "shared.txt").write_text("psycopg2-binary==2.9.10\n")
        self.assertEqual(0, self.init("--database", "postgres", "--cache", "redis", "--additional-service", "storage=garage:uploads"),
                         self.init_output.stderr)
        guidance = self.init_output.stdout.split("Suggested application dependencies", 1)[1]
        self.assertIn("redis", guidance)
        self.assertIn("boto3", guidance)
        self.assertNotIn("psycopg", guidance)
        self.assertIn("requirements.txt", guidance)

    def test_plain_app_writes_config_stubs_and_ignore_files(self):
        self.assertEqual(0, self.init())
        config = ShipConfig.read(self.root)
        self.assertEqual(("generic", "main:app", "3.14", "uvicorn"), (config.framework, config.app, config.python, config.server))
        self.assertEqual({"development": ["app:8000"], "production": ["app:8000"]}, config.port_publishing)
        ship = self.root / "docker/ship"
        dockerfile = (ship / "Dockerfile").read_text()
        for marker in ("ghcr.io/astral-sh/uv:0.13.3", "uv sync --locked --no-dev", "uv pip install -r requirements.txt",
                       'uv pip install "$SHIP_SERVER_REQUIREMENT"', "AS production", "USER 10001:10001", "AS development"):
            self.assertIn(marker, dockerfile)
        self.assertNotIn("@", dockerfile.replace("@{", ""))
        self.assertEqual(__version__, (ship / ".ship-version").read_text().strip())
        self.assertTrue((ship / "check-python-security-floor.py").is_file())
        self.assertFalse((ship / "garage").exists())
        gitignore = (self.root / ".gitignore").read_text().splitlines()
        for rule in GITIGNORE:
            self.assertIn(rule, gitignore)
        dockerignore = (self.root / ".dockerignore").read_text()
        self.assertTrue(dockerignore.endswith(RELEASE_IGNORE_GUARD))
        self.assertIn("**/.env.*", dockerignore)
        self.assertIn("Run `ship up`", self.init_output.stdout)

    def test_detects_django_and_fastapi_with_their_targets(self):
        for fixture, framework, target in (("django_app", "django", "project.asgi:application"),
                                           ("fastapi_app", "fastapi", "main:app")):
            with self.subTest(fixture=fixture):
                for path in self.root.iterdir():
                    if path.is_file():
                        path.unlink()
                (self.root / "ship.json").unlink(missing_ok=True)
                self.copy_fixture(fixture)
                self.assertEqual(0, self.init("--force"))
                config = ShipConfig.read(self.root)
                self.assertEqual((framework, target), (config.framework, config.app))

    def test_flags_select_services_and_none_removes_them(self):
        self.assertEqual(0, self.init("--database", "mysql", "--cache", "redis", "--storage", "silo",
                                      "--silo-image", "distroless", "--search", "meilisearch", "--mail", "mailpit",
                                      "--testing", "playwright", "--frontend", "node", "--server", "hypercorn",
                                      "--python", "3.12"))
        config = ShipConfig.read(self.root)
        self.assertEqual({"database": "mysql", "cache": "redis", "storage": "silo", "search": "meilisearch",
                          "mail": "mailpit", "testing": "playwright", "frontend": "node"}, config.services)
        self.assertEqual(("distroless", "hypercorn", "3.12"), (config.silo_image, config.server, config.python))
        self.assertEqual(0, self.init("--cache", "none", "--testing", "none"))
        self.assertEqual({"database", "storage", "search", "mail", "frontend"}, set(ShipConfig.read(self.root).services))

    def test_invalid_flags_fail_without_writing(self):
        for arguments, message in ((["--database", "oracle"], "Unknown database service 'oracle'"),
                                   (["--additional-service", "broker=rabbitmq:events"], "'rabbitmq' doesn't support additional instances"),
                                   (["--framework", "bottle"], "Unknown framework 'bottle'"),
                                   (["--server", "waitress"], "Unknown web server"),
                                   (["--server", "gunicorn"], "Gunicorn (WSGI) can't serve a ASGI app"),
                                   (["--python", "3.10"], "past end of life"),
                                   (["--python", "3.13.2"], "known security vulnerabilities"),
                                   (["--silo-image", "tiny"], "standard or distroless"),
                                   (["--app", "missing:app"], "does not exist")):
            with self.subTest(arguments=arguments):
                self.assertEqual(1, self.init(*arguments))
                self.assertIn(message, self.init_output.stderr)
                self.assertFalse((self.root / "ship.json").exists())
                self.assertFalse((self.root / "docker/ship").exists())

    def test_undetectable_app_asks_for_app(self):
        (self.root / "main.py").write_text("x = 1\n")
        self.assertEqual(1, self.init())
        self.assertIn("pass it with --app", self.init_output.stderr)

    def test_existing_dockerfile_without_config_needs_force(self):
        (self.root / "docker/ship").mkdir(parents=True)
        (self.root / "docker/ship" / "Dockerfile").write_text("FROM custom\n")
        self.assertEqual(1, self.init())
        self.assertIn("use --force", self.init_output.stderr)
        self.assertEqual(0, self.init("--force"))
        self.assertIn("AS production", (self.root / "docker/ship" / "Dockerfile").read_text())


class RerunTests(ProjectTestCase):
    def test_migration_archives_managed_files_and_keeps_existing_stack_addressable(self):
        legacy = self.root / "ship"
        legacy.mkdir()
        self.write_config(app="main:app")
        (legacy / ".ship-version").write_text("0.2.0\n")
        (legacy / "Dockerfile").write_text("FROM custom\n")
        (legacy / "docker-compose.generated.yml").write_text("# running stack\n")
        self.assertEqual(0, self.init())
        launcher = self.root / "ship"
        backup = self.root / "docker/ship-legacy"
        self.assertEqual("FROM custom\n", (backup / "Dockerfile").read_text())
        self.assertIn("docker/ship/app-entrypoint.py", (self.root / "docker/ship/Dockerfile").read_text())
        with fake_docker() as docker, captured():
            self.assertEqual(0, self.ship("ps"))
            self.assertIn(str(backup / "docker-compose.generated.yml"), docker.last)
            self.assertEqual(0, self.ship("up"))
            self.assertEqual(0, self.ship("ps"))
        self.assertIn(str(self.root / "docker/ship/docker-compose.generated.yml"), docker.last)
        checked = subprocess.run([sys.executable, str(launcher), "check"], cwd=self.root.parent, check=False,
                                 capture_output=True, text=True)
        self.assertEqual(0, checked.returncode, checked.stderr)

    def test_init_preserves_a_project_owned_launcher(self):
        launch = self.root / "ship"
        launch.write_text("project-owned command\n")
        self.assertEqual(0, self.init())
        self.assertEqual("project-owned command\n", launch.read_text())
        self.assertIn("Kept the existing project path", self.init_output.stdout)

    def test_rerun_keeps_every_field_it_does_not_prompt_for_and_the_dockerfile(self):
        self.assertEqual(0, self.init())
        config = self.write_config(
            app="main:app", python="3.12", services={"cache": "redis"},
            additional_services=[AdditionalService("database", "postgres", "analytics")],
            service_names={"redis": "cache"}, external_network="shared", name="custom-name",
            publish_ports=True, host_user=False, processes={"worker": "python worker.py"},
            deploy_commands=["python migrate.py"], silo_image="distroless",
        )
        dockerfile = self.root / "docker/ship" / "Dockerfile"
        dockerfile.write_text(dockerfile.read_text() + "# my edit\n")
        self.assertEqual(0, self.init())
        # Everything carries over; init only makes the recommended server explicit.
        self.assertEqual(replace(config, server="uvicorn"), ShipConfig.read(self.root))
        self.assertTrue(dockerfile.read_text().endswith("# my edit\n"))
        self.assertIn("kept your docker/ship/Dockerfile", self.init_output.stdout)

    def test_stale_stub_warns_and_force_republishes(self):
        self.assertEqual(0, self.init())
        (self.root / "docker/ship" / ".ship-version").write_text("0.0.1\n")
        (self.root / "docker/ship" / "Dockerfile").write_text("FROM old\n")
        self.assertEqual(0, self.init())
        self.assertIn("published by python-ship 0.0.1", self.init_output.stderr)
        self.assertEqual("FROM old\n", (self.root / "docker/ship" / "Dockerfile").read_text())
        self.assertEqual(0, self.init("--force"))
        self.assertIn("AS production", (self.root / "docker/ship" / "Dockerfile").read_text())
        self.assertEqual(__version__, (self.root / "docker/ship" / ".ship-version").read_text().strip())

    def test_old_dockerfile_blocks_server_and_asset_changes_until_force(self):
        self.assertEqual(0, self.init())
        (self.root / "docker/ship" / "Dockerfile").write_text("FROM python:3.13-slim\n")
        self.assertEqual(1, self.init("--server", "hypercorn"))
        self.assertIn("cannot install the selected web server", self.init_output.stderr)
        self.assertEqual(1, self.init("--node-assets"))
        self.assertIn("nodeAssets requires a refreshed", self.init_output.stderr)
        (self.root / "package.json").write_text('{"scripts":{"build":"vite build"}}')
        (self.root / "package-lock.json").write_text('{}')
        self.assertEqual(0, self.init("--server", "hypercorn", "--node-assets", "--force"))
        dockerfile = (self.root / "docker/ship" / "Dockerfile").read_text()
        self.assertIn("AS assets", dockerfile)
        self.assertIn("COPY --from=assets /ship-assets/ /app/dist/", dockerfile)
        self.assertEqual(0, self.init("--no-node-assets"))
        self.assertFalse(ShipConfig.read(self.root).node_assets)

    def test_garage_files_are_published_and_restored(self):
        self.assertEqual(0, self.init("--storage", "garage"))
        garage = self.root / "docker/ship" / "garage"
        self.assertIn("__GARAGE_RPC_PUBLIC_ADDR__", (garage / "garage.toml").read_text())
        (garage / "garage.toml").unlink()
        self.assertEqual(0, self.init())
        self.assertTrue((garage / "garage.toml").is_file())

    def test_ignore_files_are_merged_once(self):
        (self.root / ".gitignore").write_text("node_modules\n/dist/ship/")
        (self.root / ".dockerignore").write_text("custom\n!.env.production\n")
        self.assertEqual(0, self.init())
        self.assertEqual(0, self.init())
        gitignore = (self.root / ".gitignore").read_text()
        self.assertEqual(1, gitignore.count("/dist/ship/"))
        self.assertEqual(1, gitignore.count("/.env.production"))
        self.assertTrue(gitignore.startswith("node_modules\n/dist/ship/\n"))
        dockerignore = (self.root / ".dockerignore").read_text()
        self.assertEqual(1, dockerignore.count("# python-ship release guard"))
        self.assertTrue(dockerignore.startswith("custom\n!.env.production\n"))
        self.assertTrue(dockerignore.endswith(RELEASE_IGNORE_GUARD))

    def test_gitignore_accepts_unanchored_existing_rules(self):
        (self.root / ".gitignore").write_text(".env.production\ndist/ship/\n")
        ensure_gitignore(self.root)
        self.assertNotIn("/.env.production", (self.root / ".gitignore").read_text())


class InteractiveInitTests(ProjectTestCase):
    def run_init(self, *arguments):
        with no_uv_prompt(), captured() as output:
            code = self.ship("init", *arguments)
        return code, output

    def test_picks_every_group_and_python(self):
        with answers(["generic", "main:app", "uvicorn", "database, cache, broker, tasks, storage, search, mail, testing, frontend",
                      "postgres", "redis", "None", "celery", "None", "None", "None", "playwright",
                      "Node.js (npm, Vite HMR)", "3.12"],
                     confirms=[False]):
            code, output = self.run_init()
        self.assertEqual(0, code, output.stderr)
        config = ShipConfig.read(self.root)
        self.assertEqual("generic", config.framework)
        self.assertEqual({"database": "postgres", "cache": "redis", "tasks": "celery", "testing": "playwright", "frontend": "node"},
                         config.services)
        self.assertEqual("3.12", config.python)
        self.assertIn("Select a database", output.stdout)
        self.assertIn("Plain ASGI or WSGI app (no framework)", output.stdout)
        self.assertIn("Select an object storage", output.stdout)
        database_options = output.stdout.split("Select a database:", 1)[1].split("Select a cache:", 1)[0].strip().splitlines()
        self.assertTrue(database_options[-1].endswith("None"))

    def test_defaults_keep_an_existing_selection(self):
        self.write_config(app="main:app", services={"database": "mysql", "cache": "redis"}, python="3.14")
        defaults = []

        def accept_default(*args, **kwargs):
            defaults.append(kwargs.get("default"))
            return kwargs.get("default")

        with patch.dict(os.environ, {"CI": ""}), \
                patch("python_ship.cli.interactive_terminal", return_value=True), \
                patch("python_ship.init.typer.prompt", side_effect=accept_default), \
                patch("python_ship.init.typer.confirm", side_effect=lambda label, **kwargs: label.startswith("Write configuration")):
            code, output = self.run_init()
        self.assertEqual(0, code, output.stderr)
        config = ShipConfig.read(self.root)
        self.assertEqual({"database": "mysql", "cache": "redis"}, config.services)
        self.assertEqual("3.14", config.python)

    def test_additional_instances_silo_image_and_validation_retries(self):
        prompts = ["generic", "main:app", "1",
                   "storage", "silo",
                   "database", "mysql", "Bad Name", "analytics",    # first named instance (one invalid name)
                   "1", "1", "analytics", "reports",                # second: database/postgres, name reused, then fixed
                   "distroless",                                    # silo image
                   "3.9", "3.13"]                                   # python (end-of-life first)
        with answers(prompts, confirms=[True, True, False]):
            code, output = self.run_init()
        self.assertEqual(0, code, output.stderr)
        config = ShipConfig.read(self.root)
        self.assertEqual([AdditionalService("database", "mysql", "analytics"), AdditionalService("database", "postgres", "reports")],
                         config.additional_services)
        self.assertEqual("distroless", config.silo_image)
        self.assertIn("x86-64-v2", output.stdout)
        self.assertIn("lowercase letters", output.stderr)
        self.assertIn("already used", output.stderr)
        self.assertIn("past end of life", output.stderr)

    def test_invalid_choice_is_asked_again(self):
        with answers(["9", "generic", "main:app", "uvicorn", "None", "Use only the app", "3.13"]):
            code, output = self.run_init()
        self.assertEqual(0, code, output.stderr)
        self.assertIn("'9' is not a valid choice", output.stderr)

    def test_flags_skip_their_questions(self):
        with answers(["None"], confirms=[False]):
            code, output = self.run_init("--framework", "generic", "--app", "main:app", "--server", "uvicorn",
                                         "--database", "postgres", "--cache", "redis", "--python", "3.13")
        self.assertEqual(0, code, output.stderr)
        self.assertEqual({"database": "postgres", "cache": "redis"}, ShipConfig.read(self.root).services)

    def test_app_only_asks_for_just_the_app_service_name(self):
        self.copy_fixture("fastapi_app")
        with answers(["fastapi", "main:app", "uvicorn", "None", "Use only the app", "3.13"], service_names=["demo-app"]) as prompts:
            code, output = self.run_init()
        self.assertEqual(0, code, output.stderr)
        self.assertIn("Set up this project with just the app?", output.stdout)
        self.assertIn('Keep the default "app" if you are unsure', output.stdout)
        self.assertIn("Choose services", output.stdout)
        self.assertFalse(any(call.args[0].startswith("Compose service name for") for call in prompts.call_args_list))
        config = ShipConfig.read(self.root)
        self.assertEqual({}, config.services)
        self.assertEqual({"app": "demo-app"}, config.service_names)
        self.assertEqual({"development": ["demo-app:8000"], "production": ["demo-app:8000"]}, config.port_publishing)
        self.assertIn("Review setup", output.stdout)
        self.assertNotIn("Planned ship.json", output.stdout)

    def test_port_prompt_reserves_configured_ports_and_writes_only_confirmed_changes(self):
        env = self.root / ".env"
        old = "APP_PORT=9000 # keep this note\nPOSTGRES_HOST_PORT_5432=9000\nUNCHANGED=hello\n"
        env.write_text(old)
        ports = {"Publish ports in development (comma-separated, or none)": "app:8000,postgres:5432",
                 "Publish ports in production (comma-separated, or none)": "app:8000",
                 "Production host port for App HTTP (app) · 8000/TCP": "8500"}
        flags = ("--framework", "generic", "--app", "main:app", "--server", "uvicorn", "--database", "postgres", "--python", "3.13")
        with answers(["None"], confirms=[False], port_answers=ports, write=False):
            code, output = self.run_init(*flags)
        self.assertEqual(0, code, output.stderr)
        self.assertIn("Initialization cancelled", output.stdout)
        self.assertEqual(old, env.read_text())
        self.assertFalse((self.root / "ship.json").exists())
        with answers(["None"], confirms=[False], port_answers=ports):
            code, output = self.run_init(*flags)
        self.assertEqual(0, code, output.stderr)
        self.assertIn("APP_PORT=9000 # keep this note", env.read_text())
        self.assertIn("POSTGRES_HOST_PORT_5432=9001", env.read_text())
        self.assertIn("UNCHANGED=hello", env.read_text())
        self.assertIn('APP_PORT="8500"', (self.root / ".env.production").read_text())

    def test_choose_services_reopens_the_full_picker_after_selecting_none(self):
        with answers(["database", "None", "Choose services", "broker", "RabbitMQ"], confirms=[False, False]):
            code, output = self.run_init("--framework", "generic", "--app", "main:app", "--server", "uvicorn", "--python", "3.13")
        self.assertEqual(0, code, output.stderr)
        self.assertEqual(2, output.stdout.count("Select kinds of service:"))
        self.assertEqual({"broker": "rabbitmq"}, ShipConfig.read(self.root).services)

    def test_named_only_picker_uses_each_providers_capability(self):
        class SingleCache(RedisService):
            key = "single-cache"
            label = "Single-instance cache"
            supports_named_instances = False

        class NamedTelemetry(RedisService):
            key = "telemetry-cache"
            group = "telemetry"
            label = "Telemetry cache"
            supports_named_instances = True

        self.write_config(extensions=["single", "telemetry"])
        extensions = {"python_ship.services": [FakeEntryPoint("single", SingleCache), FakeEntryPoint("telemetry", NamedTelemetry)]}
        choices = ["None", "cache", "redis", "reports", "telemetry", "Telemetry cache", "logs"]
        with entry_points_for(extensions), answers(choices, confirms=[True, True, False]):
            code, output = self.run_init("--framework", "generic", "--app", "main:app", "--server", "uvicorn", "--python", "3.13")
        self.assertEqual(0, code, output.stderr)
        self.assertNotIn("Set up this project with just the app?", output.stdout)
        self.assertNotIn("Single-instance cache", output.stdout)
        self.assertNotIn("Named service instances", output.stdout)
        config = ShipConfig.read(self.root)
        self.assertEqual([AdditionalService("cache", "redis", "reports"), AdditionalService("telemetry", "telemetry-cache", "logs")],
                         config.additional_services)

    def test_service_names_are_validated_and_kept_when_editing_another_name(self):
        flags = ("--name", "billing", "--network", "proxy", "--framework", "generic", "--app", "main:app",
                 "--server", "uvicorn", "--cache", "redis", "--python", "3.13")
        with answers(["None"], confirms=[False], service_names=["redis", "billing-app", "billing-cache"]):
            code, output = self.run_init(*flags)
        self.assertEqual(0, code, output.stderr)
        self.assertIn('The name "redis" is already used', output.stderr)
        self.assertIn('"billing-app"', output.stdout)
        config = ShipConfig.read(self.root)
        self.assertEqual({"app": "billing-app", "redis": "billing-cache"}, config.service_names)
        services = self.model(config, production=True)["services"]
        self.assertIn("external_0", services["billing-app"]["networks"])
        self.assertIn("billing-cache", services)

        with answers(["None"], confirms=[False], service_names=["app"]):
            code, output = self.run_init(*flags)
        self.assertEqual(0, code, output.stderr)
        self.assertEqual({"redis": "billing-cache"}, ShipConfig.read(self.root).service_names)

    def test_no_interaction_flag_never_prompts(self):
        with patch("python_ship.cli.interactive_terminal", return_value=True), \
                patch("python_ship.init.typer.prompt", side_effect=AssertionError("prompted")):
            self.assertEqual(0, self.init())


class ViteReminderTests(ProjectTestCase):
    def test_reminder_only_when_vite_config_lacks_a_host(self):
        (self.root / "package.json").write_text(json.dumps({"devDependencies": {"vite": "^7"}}))
        self.assertEqual(0, self.init("--frontend", "node"))
        self.assertIn("host: '0.0.0.0'", self.init_output.stderr)
        (self.root / "vite.config.js").write_text("export default { server: { host: '0.0.0.0' } }\n")
        self.assertEqual(0, self.init())
        self.assertNotIn("host: '0.0.0.0'", self.init_output.stderr)
        (self.root / "vite.config.js").unlink()
        (self.root / "vite.config.cjs").write_text("module.exports = { server: { host: true } }\n")
        self.assertEqual(0, self.init())
        self.assertNotIn("host: '0.0.0.0'", self.init_output.stderr)

    def test_snippet_publishes_the_port_and_origin(self):
        from python_ship.init import VITE_SNIPPET
        for fragment in ("host: '0.0.0.0'", "process.env.VITE_PORT", "strictPort: true", "origin: `http://localhost:${port}`"):
            self.assertIn(fragment, VITE_SNIPPET)


class UvRequirementTests(ProjectTestCase):
    def test_declining_or_failing_uv_writes_nothing(self):
        for answer, failure in (("no", None), ("yes", ConfigError("installer failed"))):
            with self.subTest(answer=answer), \
                    patch("python_ship.uv.locate_uv", return_value=None), \
                    patch("builtins.input", return_value=answer), \
                    patch("python_ship.uv._install_uv", side_effect=failure) as installer, captured() as output:
                self.assertEqual(1, self.ship("init", "-n"))
            self.assertFalse(installer.called)
            self.assertIn("uv", output.stderr)
            self.assertEqual(["main.py"], sorted(path.name for path in self.root.iterdir()))

    def test_noninteractive_missing_uv_never_runs_an_installer(self):
        with patch("python_ship.uv.locate_uv", return_value=None), \
                patch("builtins.input", side_effect=AssertionError("prompted")), \
                patch("python_ship.uv._install_uv") as installer, captured() as output:
            self.assertEqual(1, self.ship("init", "-n"))
        installer.assert_not_called()
        self.assertIn("non-interactive", output.stderr)
        self.assertEqual(["main.py"], sorted(path.name for path in self.root.iterdir()))

    def test_uv_is_checked_after_validation(self):
        with patch("python_ship.init.require_uv") as require, captured():
            self.assertEqual(1, self.ship("init", "-n", "--app", "missing:app"))
        require.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class ServerSuggestionTests(ProjectTestCase):
    def test_recommended_server_follows_the_app_interface(self):
        cases = (
            ("fastapi_app", None, "fastapi", "uvicorn"),
            ("flask_app", None, "flask", "gunicorn"),
            ("django_app", None, "django", "uvicorn"),
        )
        for fixture, _, framework, server in cases:
            with self.subTest(fixture=fixture):
                for path in list(self.root.iterdir()):
                    if path.is_file():
                        path.unlink()
                self.copy_fixture(fixture)
                self.assertEqual(0, self.init("--force"), self.init_output.stderr)
                config = ShipConfig.read(self.root)
                self.assertEqual((framework, server), (config.framework, config.server))

    def test_plain_wsgi_function_gets_gunicorn_and_asgi_servers_are_refused(self):
        (self.root / "main.py").write_text(
            "def app(environ, start_response):\n"
            "    start_response('200 OK', [('Content-Type', 'text/plain')])\n"
            "    return [b'wsgi']\n")
        self.assertEqual(0, self.init())
        self.assertEqual("gunicorn", ShipConfig.read(self.root).server)
        self.assertEqual(1, self.init("--server", "uvicorn"))
        self.assertIn("Uvicorn (ASGI) can't serve a WSGI app; use one of gunicorn, granian", self.init_output.stderr)
        self.assertEqual(0, self.init("--server", "granian"))

    def test_interactive_picker_lists_only_compatible_servers(self):
        self.copy_fixture("flask_app")
        with answers(["flask", "app:app", "2", "None", "Use only the app", "3.13"]):
            with no_uv_prompt(), captured() as output:
                self.assertEqual(0, self.ship("init"))
        self.assertIn("Select a web server for this WSGI app", output.stdout)
        self.assertIn("Gunicorn (WSGI) (recommended)", output.stdout)
        self.assertNotIn("Uvicorn", output.stdout)
        self.assertEqual("granian", ShipConfig.read(self.root).server)

    def test_existing_compatible_server_is_kept_and_incompatible_one_replaced(self):
        self.write_config(app="main:app", server="hypercorn")
        self.assertEqual(0, self.init())
        self.assertEqual("hypercorn", ShipConfig.read(self.root).server)
        self.copy_fixture("flask_app")
        self.assertEqual(0, self.init("--framework", "flask", "--app", "app:app", "--force"))
        self.assertEqual("gunicorn", ShipConfig.read(self.root).server)
