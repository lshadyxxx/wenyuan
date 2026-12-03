"""OS metadata boundary tests; actual kernel enforcement is tested separately."""
import importlib
import os
from pathlib import PurePosixPath
import sys
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform == 'linux', 'Linux cgroup/process resource boundary')
class TaskCeilingTests(unittest.TestCase):
    def setUp(self):
        self.worker = importlib.import_module('app.processing.engines.builtin.extended_office.uno_worker')
        self.files = {
            '/proc/self/cgroup': '0::/' + chr(10),
            '/proc/self/mountinfo': '1 0 0:25 / /sys/fs/cgroup ro,nosuid,nodev,noexec - cgroup2 cgroup rw',
            '/sys/fs/cgroup/pids.max': '128',
            '/sys/fs/cgroup/pids.current': '7',
            '/sys/fs/cgroup/cgroup.procs': str(os.getpid()),
        }
        self.links = set()
        self.missing = set()
        self.redirect = {}
        files, links, missing, redirect = self.files, self.links, self.missing, self.redirect

        class MetadataPath(PurePosixPath):
            def read_text(self, **kwargs):
                if str(self) in missing:
                    raise PermissionError(str(self))
                return files[str(self)]

            def is_symlink(self):
                return str(self) in links

            def resolve(self, strict=False):
                if str(self) in missing:
                    raise PermissionError(str(self))
                return MetadataPath(redirect.get(str(self), str(self)))

        self.path_type = MetadataPath

    def invoke(self):
        with patch.object(self.worker, 'Path', self.path_type):
            return self.worker.restrict_processes()

    def rejected(self):
        with patch.object(self.worker.resource, 'setrlimit') as limit:
            with self.assertRaisesRegex(RuntimeError, 'verified read-only cgroup v2'):
                self.invoke()
            limit.assert_called_once_with(self.worker.resource.RLIMIT_NPROC, (128, 128))

    def test_verified_container_ceiling_preserves_stricter_inherited_rlimit(self):
        with patch.object(self.worker.resource, 'setrlimit') as limit:
            self.assertEqual(self.invoke(), 128)
            limit.assert_not_called()

    def test_unbounded_oversized_zero_negative_and_malformed_ceilings_fail_closed(self):
        for value in ('max', '129', '256', '0', '-1', '1.0', '', '１２８'):
            with self.subTest(maximum=value):
                self.files['/sys/fs/cgroup/pids.max'] = value
                self.rejected()

    def test_invalid_task_usage_fails_closed(self):
        for value in ('0', '129', 'max', '-1', ''):
            with self.subTest(current=value):
                self.files['/sys/fs/cgroup/pids.current'] = value
                self.rejected()

    def test_v1_mixed_delegated_escape_and_duplicate_membership_fail_closed(self):
        for value in ('1:pids:/', '0::/delegated', '0::/../escape', '0::/' + chr(10) + '1:pids:/',
                      '0::/' + chr(10) + '0::/', ''):
            with self.subTest(membership=value):
                self.files['/proc/self/cgroup'] = value
                self.rejected()

    def test_wrong_writable_delegated_or_ambiguous_mount_fails_closed(self):
        original = self.files['/proc/self/mountinfo']
        for value in (original.replace('cgroup2', 'cgroup'), original.replace('ro,nosuid', 'rw,nosuid'),
                      original.replace('0:25 / ', '0:25 /delegated '), original + chr(10) + original, ''):
            with self.subTest(mount=value):
                self.files['/proc/self/mountinfo'] = value
                self.rejected()

    def test_unreadable_symlink_or_escaped_metadata_fails_closed(self):
        for name in self.files:
            with self.subTest(unreadable=name):
                self.missing.add(name)
                self.rejected()
                self.missing.clear()
        for name in ('/sys/fs/cgroup', '/sys/fs/cgroup/pids.max',
                     '/sys/fs/cgroup/pids.current', '/sys/fs/cgroup/cgroup.procs'):
            with self.subTest(symlink=name):
                self.links.add(name)
                self.rejected()
                self.links.clear()
            with self.subTest(escape=name):
                self.redirect[name] = '/outside'
                self.rejected()
                self.redirect.clear()

    def test_process_must_belong_to_the_bounded_cgroup(self):
        self.files['/sys/fs/cgroup/cgroup.procs'] = '2147483647'
        self.rejected()


if __name__ == '__main__':
    unittest.main(verbosity=2)
