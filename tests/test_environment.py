"""Environment merging, setup automation, cancellation and wizard replay."""
from unittest.mock import patch

from python_ship.config import ShipConfig
from python_ship.environment import ensure_environment
from python_ship.production import read_env
from python_ship.wizard import Wizard
from tests.helpers import ProjectTestCase, captured, no_uv_prompt


class EnvironmentTests(ProjectTestCase):
    def test_init_shows_environment_changes_and_masks_credentials(self):
        (self.root / ".env").write_text('DB_HOST="old # hostname" # local connection\nDB_PASSWORD=local-test-secret\nUNRELATED=custom-value\n')
        (self.root / ".env.production").write_text("DB_PASSWORD=production-test-secret\nVITE_PORT=5173\n")
        self.assertEqual(0, self.init("--database", "postgres", "--frontend", "node"), self.init_output.stderr)
        output = self.init_output.stdout
        for text in (".env\n", ".env.example\n", ".env.production\n", "DB_HOST", "postgres", "Updated", "Removed", "******"):
            self.assertIn(text, output)
        for secret in ("local-test-secret", "production-test-secret", "custom-value"):
            self.assertNotIn(secret, output)
        self.assertIn("DB_HOST=postgres # local connection", (self.root / ".env").read_text())
        self.assertEqual("local-test-secret", read_env(self.root / ".env")["DB_PASSWORD"])
        self.assertEqual("production-test-secret", read_env(self.root / ".env.production")["DB_PASSWORD"])
        self.assertNotIn("VITE_PORT", read_env(self.root / ".env.production"))

    def test_templates_explain_defaults_and_keep_local_credentials_and_tools_private(self):
        self.copy_fixture("django_app")
        (self.root / ".env").write_text("PROJECT_TOKEN=local-secret\nVITE_PORT=5180\n")
        config = ShipConfig(framework="django", app="project.asgi:application",
                            services={"database": "mysql", "frontend": "node", "testing": "selenium"})
        ensure_environment(config, self.root)
        development = read_env(self.root / ".env")
        example = read_env(self.root / ".env.example")
        production = read_env(self.root / ".env.production")
        self.assertEqual("project.settings", development["DJANGO_SETTINGS_MODULE"])
        self.assertEqual("5180", development["VITE_PORT"])
        self.assertEqual("rootship", development["DB_ROOT_PASSWORD"])
        self.assertEqual("", example["DB_ROOT_PASSWORD"])
        self.assertEqual("", example["PROJECT_TOKEN"])
        self.assertEqual("", production["PROJECT_TOKEN"])
        self.assertEqual("mysql", production["DB_HOST"])
        self.assertNotIn("VITE_PORT", production)
        self.assertNotIn("SELENIUM_REMOTE_URL", production)
        self.assertIn("# Database", (self.root / ".env.example").read_text())

    def test_preserves_values_comments_and_appends_empty_production_credentials(self):
        (self.root / ".env").write_text("# local choice\nDB_PASSWORD=custom-password\n# DB_HOST=old\n")
        (self.root / ".env.production").write_text("# production\nDB_PASSWORD=production-password\n")
        config = ShipConfig(app="main:app", services={"database": "mysql"})
        ensure_environment(config, self.root)
        development = (self.root / ".env").read_text()
        self.assertTrue(development.startswith("# local choice\nDB_PASSWORD=custom-password\n# DB_HOST=old\n"))
        self.assertIn('DB_HOST="mysql"', development)
        production = (self.root / ".env.production").read_text()
        self.assertIn("DB_ROOT_PASSWORD=\n", production)
        self.assertNotIn("rootship", production)
        ensure_environment(config, self.root)
        self.assertEqual(development, (self.root / ".env").read_text())

    def test_mercure_port_updates_generated_local_url_and_keeps_custom_one(self):
        config = ShipConfig(services={"broadcasting": "mercure"}, port_publishing={"development": ["mercure:80"], "production": []})
        ensure_environment(config, self.root)
        path = self.root / ".env"
        example = self.root / ".env.example"
        example.write_text("MERCURE_PUBLIC_URL=https://custom.example/.well-known/mercure\n")
        ensure_environment(config, self.root, {"development": {"MERCURE_PORT": "18002"}, "production": {}})
        self.assertEqual("http://localhost:18002/.well-known/mercure", read_env(path)["MERCURE_PUBLIC_URL"])
        self.assertEqual("https://custom.example/.well-known/mercure", read_env(example)["MERCURE_PUBLIC_URL"])

    def test_automation_covers_instances_http_processes_and_networks(self):
        self.assertEqual(0, self.init("--name", "example", "--additional-service", "database=mongodb:analytics",
            "--process", 'socket={"command":["python","socket.py"],"http":{"port":8081,"role":"websocket"}}',
            "--network", "proxy", "--network", "metrics", "--deploy-command", "python migrate.py"), self.init_output.stderr)
        config = ShipConfig.read(self.root)
        self.assertEqual("example", config.name)
        self.assertEqual(["proxy", "metrics"], config.external_networks)
        self.assertEqual("analytics", config.additional_services[0].name)
        self.assertEqual(0, self.init("--remove-instance", "analytics", "--remove-process", "socket", "--no-network"))
        config = ShipConfig.read(self.root)
        self.assertEqual([], config.additional_services)
        self.assertEqual({}, config.processes)
        self.assertEqual([], config.external_networks)

    def test_cancellation_writes_nothing(self):
        from python_ship.init import InitOptions, _run_init
        with patch("python_ship.init.resolve_config", return_value=ShipConfig(name="example", app="main:app")), \
                patch("python_ship.init.wizard.prompt", side_effect=lambda label, **kw: kw["default"]), \
                patch("python_ship.init.wizard.confirm", return_value=False), no_uv_prompt(), captured():
            self.assertEqual(0, _run_init(self.root, InitOptions(interactive=True)))
        self.assertEqual(["main.py"], [path.name for path in self.root.iterdir()])

    def test_wizard_rewinds_and_replays_only_the_unchanged_prefix(self):
        session = Wizard(False)
        with patch("python_ship.wizard.typer.prompt", side_effect=["first", "second", "changed"]):
            self.assertEqual("first", session.ask("text", "A"))
            self.assertEqual("second", session.ask("text", "B"))
            session.rewind()
            self.assertEqual("first", session.ask("text", "A"))
            self.assertEqual("changed", session.ask("text", "B"))
