"""Actual kernel and process-lifecycle regression, using the production worker."""
import errno
import json
import os
from pathlib import Path
import subprocess
import signal
import threading
import sys
import tempfile
import time
import unittest


@unittest.skipUnless(os.environ.get('F3_REPAIR_RUNTIME') == '1', 'production image runtime opt-in')
class RuntimeSecurityTests(unittest.TestCase):
    def assert_no_office_processes(self):
        deadline = time.monotonic() + 6
        while True:
            survivors = []
            for entry in Path('/proc').iterdir():
                if entry.name.isdecimal() and int(entry.name) != os.getpid():
                    try:
                        command = (entry / 'cmdline').read_bytes()
                    except OSError:
                        continue
                    if b'uno_worker.py' in command or b'/usr/lib/libreoffice/' in command:
                        survivors.append((entry.name, command))
            if not survivors or time.monotonic() >= deadline:
                self.assertEqual(survivors, [])
                return
            time.sleep(.05)

    def test_kernel_network_filesystem_and_process_limits(self):
        code = '''
import ctypes, errno, json, os, pathlib, socket, sys, threading
from app.processing.engines.builtin.extended_office import uno_worker as worker
root=pathlib.Path(sys.argv[1])
assert worker.restrict_processes()==128
worker.restrict_network()
worker.restrict_filesystem(root)
assert (root/'allowed').read_text()=='allowed'
(root/'created').write_text('created')
for name in [str(root.parent/'outside'), '/proc/self/environ', '/samples/minimal.doc']:
    try: pathlib.Path(name).read_bytes()
    except PermissionError: pass
    else: raise AssertionError('outside read allowed: '+name)
for family in (socket.AF_INET,socket.AF_INET6):
    try: socket.socket(family,socket.SOCK_STREAM)
    except PermissionError as error: assert error.errno==errno.EPERM
    else: raise AssertionError('network socket allowed')
unix=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
unix.close()
lib=ctypes.CDLL(None,use_errno=True)
assert lib.syscall(425,1,0)==-1 and ctypes.get_errno()==errno.EPERM
stop=threading.Event()
threads=[]
try:
    for number in range(129):
        thread=threading.Thread(target=stop.wait,daemon=True)
        try:thread.start()
        except RuntimeError:break
        threads.append(thread)
    assert 0<len(threads)<128, len(threads)
finally:
    stop.set()
    for thread in threads:thread.join()
print(json.dumps({'network_denied':True,'outside_reads_denied':True,'io_uring_denied':True,'task_ceiling_enforced':True,'created_threads':len(threads)}))
'''
        with tempfile.TemporaryDirectory(prefix='r1-safety-') as directory:
            parent = Path(directory)
            root = parent / 'job'
            root.mkdir()
            (root / 'allowed').write_text('allowed')
            (parent / 'outside').write_text('must not read')
            result = subprocess.run([sys.executable, '-c', code, str(root)], capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            print(result.stdout.decode().strip(), flush=True)

    def test_actual_worker_one_second_timeout_reaps_descendants(self):
        from app.processing.engines.builtin.extended_office.conversion import WORKER
        with tempfile.TemporaryDirectory(prefix='r1-timeout-') as directory:
            root = Path(directory)
            (root / 'input.ppt').write_bytes(Path('/samples/minimal.ppt').read_bytes())
            job = {'root': str(root), 'format': 'ppt', 'soffice': '/usr/bin/soffice',
                   'timeout': 1, 'output_limit': 104857600}
            # A small document may convert in less than a second. Pause the
            # real child after it starts, so this verifies deadline cleanup
            # rather than relying on machine speed to exceed the deadline.
            observed = threading.Event()
            finished = threading.Event()
            def pause_office():
                while not finished.wait(.001):
                    for entry in Path('/proc').iterdir():
                        if not entry.name.isdecimal():
                            continue
                        try:
                            if b'/usr/lib/libreoffice/program/soffice.bin' in (entry / 'cmdline').read_bytes():
                                os.kill(int(entry.name), signal.SIGSTOP)
                                observed.set()
                                return
                        except (OSError, ProcessLookupError):
                            continue
            watcher = threading.Thread(target=pause_office, daemon=True)
            watcher.start()
            before = time.monotonic()
            try:
                result = subprocess.run(['/usr/bin/python3', '-I', str(WORKER)],
                                        input=json.dumps(job).encode(), capture_output=True, timeout=10)
                self.assertTrue(observed.is_set(), 'test must pause a real Office child')
                self.assertNotEqual(result.returncode, 0, (result.stdout, result.stderr))
                self.assertLess(time.monotonic() - before, 8)
                self.assertEqual(json.loads(result.stdout), {'error': 'office_conversion_failed'})
            finally:
                finished.set()
                watcher.join(timeout=2)
        self.assert_no_office_processes()

    def test_parse_local_timeout_reaps_office_after_parent_death(self):
        from app.core.config import Settings
        from app.core.parsing_errors import ParserError
        from app.processing.engines import ParserInput
        from app.processing.engines.builtin import BuiltinEngine
        from app.processing.engines.local import parse_local
        source = ParserInput(Path('/samples/minimal.ppt').read_bytes(), 'minimal.ppt', 'ppt', None)
        observed = threading.Event()
        finished = threading.Event()
        def pause_office():
            while not finished.wait(.02):
                for entry in Path('/proc').iterdir():
                    if not entry.name.isdecimal():
                        continue
                    try:
                        if b'/usr/lib/libreoffice/program/soffice.bin' in (entry / 'cmdline').read_bytes():
                            os.kill(int(entry.name), signal.SIGSTOP)
                            observed.set()
                            return
                    except (OSError, ProcessLookupError):
                        continue
        watcher = threading.Thread(target=pause_office, daemon=True)
        watcher.start()
        before = time.monotonic()
        try:
            with self.assertRaises(ParserError) as error:
                parse_local(BuiltinEngine(Settings(_env_file=None)), source, 5)
            self.assertEqual(error.exception.code, 'parser_local_timeout')
            self.assertTrue(observed.is_set(), 'test must reach a real Office child')
            self.assertLess(time.monotonic() - before, 10)
        finally:
            finished.set()
            watcher.join(timeout=2)
        self.assert_no_office_processes()

    def test_successful_runs_leave_no_orphan_workers(self):
        self.assert_no_office_processes()


if __name__ == '__main__':
    unittest.main(verbosity=2)
