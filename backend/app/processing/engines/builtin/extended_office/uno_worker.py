"""Standalone system-python3-uno child; intentionally no application imports.

Linux resource and network restrictions apply BEFORE soffice starts. This script
uses only the Python standard library plus distro python3-uno and libseccomp.
"""
import ctypes
import errno
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import time
import uuid


def restrict_network():
    """Inherited kernel filter: only AF_UNIX sockets; deny io_uring bypass."""
    lib = ctypes.CDLL('libseccomp.so.2', use_errno=True)
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    class Comparison(ctypes.Structure):
        _fields_ = [('arg', ctypes.c_uint), ('op', ctypes.c_uint),
                    ('datum_a', ctypes.c_uint64), ('datum_b', ctypes.c_uint64)]
    context = lib.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
    if not context:
        raise RuntimeError('seccomp unavailable')
    deny = 0x50000 | errno.EPERM
    try:
        socket_call = lib.seccomp_syscall_resolve_name(b'socket')
        if socket_call < 0:
            raise RuntimeError('socket syscall unavailable')
        # SCMP_CMP_NE=1; socket domain must equal AF_UNIX=1.
        if lib.seccomp_rule_add(context, deny, socket_call, 1, Comparison(0, 1, 1, 0)) != 0:
            raise RuntimeError('socket restriction failed')
        for name in (b'io_uring_setup', b'socketcall'):
            syscall = lib.seccomp_syscall_resolve_name(name)
            if syscall >= 0 and lib.seccomp_rule_add(context, deny, syscall, 0) != 0:
                raise RuntimeError('network bypass restriction failed')
        if lib.seccomp_load(context) != 0:
            raise RuntimeError('network restriction unavailable')
    finally:
        lib.seccomp_release(context)


def restrict_filesystem(root):
    """Landlock makes local file/linked-object access fail outside this job.

    Only distro runtime/font paths are readable. Other uploads, application
    settings, home directories and service credentials are not accessible.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    abi = libc.syscall(444, 0, 0, 1)  # landlock_create_ruleset VERSION
    if abi < 1:
        raise RuntimeError('Landlock isolation unavailable')
    class Ruleset(ctypes.Structure):
        _fields_ = [('handled_access_fs', ctypes.c_uint64)]
    class PathRule(ctypes.Structure):
        _pack_ = 1
        _fields_ = [('allowed_access', ctypes.c_uint64), ('parent_fd', ctypes.c_int32)]
    # ABI1 covers execute/read/write plus file/directory creation and removal.
    # REFER (ABI2) and TRUNCATE (ABI3) are handled when the kernel supports them.
    handled = (1 << 13) - 1
    if abi >= 2:
        handled |= 1 << 13
    if abi >= 3:
        handled |= 1 << 14
    attrs = Ruleset(handled)
    fd = libc.syscall(444, ctypes.byref(attrs), ctypes.sizeof(attrs), 0)
    if fd < 0:
        raise RuntimeError('Landlock ruleset failed')
    read = (1 << 0) | (1 << 2) | (1 << 3)
    try:
        # LibreOffice SingleOfficeIPC binds a local socket under /tmp even
        # with OSL_SOCKET_PATH set. Only directory listing/socket create/unlink
        # is allowed there: no regular file read, write, create or truncate.
        paths = [(str(root), handled), ('/tmp', (1 << 3) | (1 << 9) | (1 << 5))]
        for path in ('/usr', '/lib', '/lib64', '/etc/fonts', '/etc/libreoffice',
                     '/var/cache/fontconfig', '/sys/devices/system/cpu'):
            if Path(path).exists():
                paths.append((path, read))
        for path in ('/etc/passwd', '/etc/group', '/etc/nsswitch.conf', '/etc/ld.so.cache',
                     '/etc/localtime', '/etc/papersize', '/proc/cpuinfo', '/proc/meminfo'):
            if Path(path).is_file():
                paths.append((path, 1 << 2))
        for path in ('/dev/null', '/dev/urandom', '/dev/random'):
            if Path(path).exists():
                paths.append((path, (1 << 1) | (1 << 2)))
        for path, access in paths:
            opened = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rule = PathRule(access, opened)
                if libc.syscall(445, fd, 1, ctypes.byref(rule), 0) < 0:
                    raise RuntimeError('Landlock path rule failed')
            finally:
                os.close(opened)
        if libc.prctl(38, 1, 0, 0, 0) != 0 or libc.syscall(446, fd, 0) != 0:
            raise RuntimeError('Landlock enforcement failed')
    finally:
        os.close(fd)


def restrict_processes():
    """Require an immutable container task ceiling instead of a host-UID quota.

    RLIMIT_NPROC counts every thread with the same real host UID, including
    unrelated API/worker containers. A read-only, namespace-root cgroup v2
    pids.max <=128 is stricter: it bounds this entire container's processes
    AND threads, including all descendants of concurrent conversions.
    Unknown mount layouts and unbounded/delegated cgroups fail closed.
    """
    try:
        membership = Path('/proc/self/cgroup').read_text(encoding='ascii').splitlines()
        if membership != ['0::/']:
            raise ValueError('not a unified namespace-root cgroup')
        mounts = []
        for line in Path('/proc/self/mountinfo').read_text(encoding='ascii').splitlines():
            before, separator, after = line.partition(' - ')
            fields, filesystem = before.split(), after.split()
            if separator and len(fields) >= 6 and fields[4] == '/sys/fs/cgroup':
                mounts.append((fields, filesystem))
        if len(mounts) != 1:
            raise ValueError('ambiguous cgroup mount')
        fields, filesystem = mounts[0]
        if (fields[3] != '/' or not filesystem or filesystem[0] != 'cgroup2'
                or 'ro' not in fields[5].split(',')):
            raise ValueError('cgroup mount must be read-only v2 namespace root')
        root = Path('/sys/fs/cgroup')
        for path in (root, root / 'pids.max', root / 'pids.current', root / 'cgroup.procs'):
            if path.is_symlink() or path.resolve(strict=True) != path:
                raise ValueError('cgroup path is not canonical')
        maximum = (root / 'pids.max').read_text(encoding='ascii').strip()
        current = (root / 'pids.current').read_text(encoding='ascii').strip()
        if not maximum.isascii() or not maximum.isdecimal() or not 1 <= int(maximum) <= 128:
            raise ValueError('container task ceiling must be at most 128')
        if not current.isascii() or not current.isdecimal() or not 1 <= int(current) <= int(maximum):
            raise ValueError('invalid container task usage')
        members = (root / 'cgroup.procs').read_text(encoding='ascii').splitlines()
        if str(os.getpid()) not in members:
            raise ValueError('process is not in the bounded cgroup')
        # Membership cannot move: the cgroup hierarchy is read-only. Verify
        # again rather than trusting a mount for a different process/domain.
        if Path('/proc/self/cgroup').read_text(encoding='ascii').splitlines() != membership:
            raise ValueError('cgroup membership changed')
        return int(maximum)
    except (OSError, ValueError, UnicodeError):
        resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
        raise RuntimeError('Office conversion requires a verified read-only cgroup v2 pids.max <=128') from None


def check_runtime():
    if sys.platform != 'linux' or os.geteuid() == 0:
        raise RuntimeError('non-root Linux isolation required')
    import uno  # distro python3-uno, NEVER PyPI uno
    ctypes.CDLL('libseccomp.so.2')
    return uno


def cleanup(server):
    # Office has its own process group; subreaper adopts every grandchild.
    # Repeat group kill/reap to cover forks racing with the first signal.
    if server is None:
        return
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        try:
            os.killpg(server.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            server.wait(timeout=.1)
        except subprocess.TimeoutExpired:
            continue
        any_child = False
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if not pid:
                any_child = True
                break
        if any_child:
            time.sleep(.02)


def convert(job):
    root = Path(job['root']).resolve(strict=True)
    os.environ['OSL_SOCKET_PATH'] = str(root)
    os.environ['TMPDIR'] = str(root)
    os.environ['HOME'] = str(root)
    uno = check_runtime()
    from com.sun.star.beans import PropertyValue
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise RuntimeError('subreaper unavailable')
    # Parent parser termination must not orphan an active Office process.
    if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:
        raise RuntimeError('parent death tracking unavailable')
    src = root / ('input.' + job['format'])
    ext, filter_name, service = {
        'doc': ('docx', 'Office Open XML Text', 'com.sun.star.text.TextDocument'),
        'rtf': ('docx', 'Office Open XML Text', 'com.sun.star.text.TextDocument'),
        'ppt': ('pptx', 'Impress MS PowerPoint 2007 XML', 'com.sun.star.presentation.PresentationDocument'),
    }[job['format']]
    out = root / ('converted.' + ext)
    if job['soffice'] != '/usr/bin/soffice' or not src.is_file() or src.is_symlink():
        raise RuntimeError('invalid conversion job')
    timeout = float(job['timeout'])
    output_limit = int(job['output_limit'])
    if not 1 <= timeout <= 120 or not 1024 <= output_limit <= 536870912:
        raise RuntimeError('invalid conversion limits')
    resource.setrlimit(resource.RLIMIT_CPU, (max(1, int(timeout)), max(2, int(timeout) + 1)))
    resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024 * 1024, 1536 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (output_limit, output_limit))
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    task_limit = restrict_processes()
    restrict_network()
    restrict_filesystem(root)
    def abort(*_):
        raise TimeoutError('conversion interrupted')
    signal.signal(signal.SIGTERM, abort)
    signal.signal(signal.SIGALRM, abort)
    signal.setitimer(signal.ITIMER_REAL, timeout)
    profile = root / 'profile'
    profile.mkdir(mode=0o700)
    user = profile / 'user'
    user.mkdir()
    # Defense in depth: prevent link updating and set Very High macro security.
    (user / 'registrymodifications.xcu').write_text(
        '<?xml version="1.0"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
        '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
        '<item oor:path="/org.openoffice.Office.Common/Load">'
        '<prop oor:name="UpdateLinks" oor:op="fuse"><value>0</value></prop></item></oor:items>', encoding='utf-8')
    pipe = 'chat35_' + uuid.uuid4().hex
    server = None
    doc = None
    def prop(name, value):
        p = PropertyValue()
        p.Name, p.Value = name, value
        return p
    # unohelper.Base implements the UNO interface; all prompts are aborted.
    import unohelper
    from com.sun.star.task import XInteractionHandler
    class AbortInteraction(unohelper.Base, XInteractionHandler):
        def handle(self, request):
            for continuation in request.getContinuations():
                if hasattr(continuation, 'abort'):
                    continuation.abort()
                    return
                if hasattr(continuation, 'select') and continuation.queryInterface(uno.getTypeByName('com.sun.star.task.XInteractionAbort')):
                    continuation.select()
                    return
    try:
        server = subprocess.Popen([job['soffice'], '-env:UserInstallation=' + profile.as_uri(),
            '--headless', '--norestore', '--nodefault', '--nofirststartwizard', '--nolockcheck',
            '--accept=pipe,name=' + pipe + ';urp;StarOffice.ComponentContext'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=str(root), close_fds=True, start_new_session=True)
        (root / 'office-process-group').write_text(str(server.pid), encoding='ascii')
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext('com.sun.star.bridge.UnoUrlResolver', local)
        deadline = time.monotonic() + min(15, timeout)
        while True:
            try:
                remote = resolver.resolve('uno:pipe,name=' + pipe + ';urp;StarOffice.ComponentContext')
                break
            except Exception:
                if server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError('UNO listener unavailable')
                time.sleep(.05)
        desktop = remote.ServiceManager.createInstanceWithContext('com.sun.star.frame.Desktop', remote)
        args = (prop('Hidden', True), prop('ReadOnly', True), prop('MacroExecutionMode', 0),
                prop('UpdateDocMode', 0), prop('Silent', True), prop('RepairPackage', False),
                prop('InteractionHandler', AbortInteraction()))
        doc = desktop.loadComponentFromURL(uno.systemPathToFileUrl(str(src)), '_blank', 0, args)
        if doc is None or not doc.supportsService(service):
            raise RuntimeError('unexpected document service')
        config = remote.ServiceManager.createInstanceWithContext('com.sun.star.configuration.ConfigurationProvider', remote)
        access = config.createInstanceWithArguments('com.sun.star.configuration.ConfigurationAccess',
                   (prop('nodepath', '/org.openoffice.Setup/Product'),))
        version = str(access.getPropertyValue('ooSetupVersionAboutBox'))
        doc.storeToURL(uno.systemPathToFileUrl(str(out)), (prop('FilterName', filter_name),
                       prop('Overwrite', False), prop('InteractionHandler', AbortInteraction())))
        doc.close(True)
        doc = None
        if not out.is_file() or out.is_symlink() or not 0 < out.stat().st_size <= output_limit:
            raise RuntimeError('invalid conversion output')
        return {'output': out.name, 'version': version, 'MacroExecutionMode': 0, 'UpdateDocMode': 0,
                'network': 'seccomp-af-unix-only', 'filesystem': 'landlock-job-and-runtime-only', 'uid': os.getuid(), 'profile_unique': True,
                'filter': filter_name, 'service': service, 'task_limit': task_limit, 'task_limit_scope': 'cgroup-v2-container'}
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        cleanup(server)


def main():
    try:
        if len(sys.argv) == 3 and sys.argv[1] == '--check':
            check_runtime()
            restrict_processes()
            restrict_network()
            restrict_filesystem(Path(sys.argv[2]).resolve(strict=True))
            print('{"ready":true}')
        else:
            job = json.loads(sys.stdin.buffer.read(8193))
            print(json.dumps(convert(job), separators=(',', ':')))
        return 0
    except Exception:
        print('{"error":"office_conversion_failed"}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
