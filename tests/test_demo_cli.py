import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from aiagentpm import cli


class DemoCommandTests(unittest.TestCase):
    def test_demo_opens_isolated_dashboard_and_cleans_up_on_stop(self):
        output = io.StringIO()
        output.isatty = lambda: True

        def inspect_dashboard(server):
            data = server.service.data
            self.assertNotEqual(data, personal)
            repos = server.service.repositories()
            self.assertEqual(len(repos), 3)
            for repo in repos:
                project = Path(repo['path'])
                self.assertTrue(project.is_relative_to(data.parent))
                self.assertTrue((project / '.git' / 'HEAD').is_file())
            browser.assert_called_once()
            url = browser.call_args.args[0]
            self.assertTrue(url.startswith(f'http://127.0.0.1:{server.server_port}/'))
            self.assertIn(f'aiagent.pm is running at {url}', output.getvalue())
            opened.append(data.parent)
            raise KeyboardInterrupt

        opened = []
        with tempfile.TemporaryDirectory() as folder:
            personal = Path(folder) / 'personal'
            with (patch.object(cli, 'default_data', return_value=personal),
                  patch.object(cli, 'free_port', return_value=0),
                  patch.object(cli.LocalServer, 'serve_forever', inspect_dashboard),
                  patch.object(cli.webbrowser, 'open') as browser, redirect_stdout(output)):
                self.assertEqual(cli.main(['demo']), 0)
            self.assertFalse(personal.exists())
            self.assertEqual(len(opened), 1)
            self.assertFalse(opened[0].exists())

    def test_explicit_paths_still_generate_persistent_examples_and_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / 'data'
            projects = Path(folder) / 'projects'
            with patch.object(cli, 'LocalServer') as server, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli.main(['--data-dir', str(data), 'demo', '--fixtures', str(projects)]), 0)
            server.assert_not_called()
            self.assertEqual([item['status'] for item in json.loads(output.getvalue())], ['synced'] * 3)
            self.assertEqual(len(cli.Service(data).repositories()), 3)
            self.assertEqual(len(list(projects.iterdir())), 3)
