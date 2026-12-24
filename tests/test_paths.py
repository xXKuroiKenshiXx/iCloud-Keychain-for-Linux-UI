import os
import tempfile
import unittest
from unittest import mock

from icp import paths


class ConfigDirTests(unittest.TestCase):
    def test_folder_is_private_and_left_untouched_once_it_is(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
            folder = paths.config_dir()
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            with mock.patch("os.chmod") as chmod:
                paths.config_dir()
            chmod.assert_not_called()
