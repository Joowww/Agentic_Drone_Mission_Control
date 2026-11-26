"""Linux-only restrictions applied BEFORE reading input; fail closed, no root required."""
import ctypes
import ctypes.util
import errno
import os
import platform
import resource
import signal
import sysconfig


def apply(root):
    if platform.machine() not in ("x86_64","aarch64"): raise RuntimeError("unsupported syscall architecture")
    libc=ctypes.CDLL(None,use_errno=True)
    libc.prctl.argtypes=[ctypes.c_int,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong]
    if libc.prctl(1,signal.SIGKILL,0,0,0)!=0: raise OSError("PDEATHSIG")
    if os.getppid()==1: raise RuntimeError("parent already exited")
    if libc.prctl(38,1,0,0,0)!=0: raise OSError("NO_NEW_PRIVS")
    lib=ctypes.CDLL(ctypes.util.find_library("seccomp") or "libseccomp.so.2")
    abi=libc.syscall(444,0,0,1)
    if abi<3: raise RuntimeError("Landlock ABI >=3 required")
    class Rule(ctypes.Structure):
        _pack_=1
        _fields_=[("allowed_access",ctypes.c_uint64),("parent_fd",ctypes.c_int)]
    handled=ctypes.c_uint64((1<<15)-1)
    fd=libc.syscall(444,ctypes.byref(handled),ctypes.sizeof(handled),0)
    if fd<0: raise OSError(ctypes.get_errno(),"landlock_create_ruleset")
    def allow(path,rights):
        pathfd=os.open(path,os.O_PATH|os.O_CLOEXEC)
        try:
            rule=Rule(rights,pathfd)
            if libc.syscall(445,fd,1,ctypes.byref(rule),0)!=0:
                raise OSError(ctypes.get_errno(),"landlock_add_rule")
        finally: os.close(pathfd)
    try:
        # Python's stdlib and dynamic libraries only; no /etc, /proc, /sys, /dev or home.
        for path in {sysconfig.get_path("stdlib"),"/lib","/usr/lib"}:
            if os.path.exists(path): allow(path,(1<<2)|(1<<3))
        for name in ("request.json","validator.py"): allow(os.path.join(root,name),1<<2)
        allow(os.path.join(root,"result.json"),(1<<1)|(1<<2)|(1<<14))
        if libc.syscall(446,fd,0)!=0: raise OSError(ctypes.get_errno(),"landlock_restrict_self")
    finally: os.close(fd)
    # All filesystem creation/rename/removal rights stay denied, including inside root.
    lib.seccomp_init.argtypes=[ctypes.c_uint32]; lib.seccomp_init.restype=ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes=[ctypes.c_char_p]; lib.seccomp_syscall_resolve_name.restype=ctypes.c_int
    lib.seccomp_rule_add.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint]
    lib.seccomp_load.argtypes=[ctypes.c_void_p]; lib.seccomp_release.argtypes=[ctypes.c_void_p]
    ctx=lib.seccomp_init(0x7fff0000)
    if not ctx: raise RuntimeError("seccomp_init")
    denied="socket socketpair connect bind listen accept accept4 sendto sendmsg recvmsg clone clone3 fork vfork execve execveat ptrace mount umount2 unshare setns bpf userfaultfd io_uring_setup open_by_handle_at reboot kill tkill tgkill pidfd_open pidfd_send_signal process_vm_readv process_vm_writev".split()
    try:
        for name in denied:
            nr=lib.seccomp_syscall_resolve_name(name.encode())
            if nr>=0 and lib.seccomp_rule_add(ctx,0x50000|errno.EPERM,nr,0)!=0: raise RuntimeError("seccomp_rule")
        if lib.seccomp_load(ctx)!=0: raise RuntimeError("seccomp_load")
    finally: lib.seccomp_release(ctx)
    for kind,limit in [(resource.RLIMIT_AS,128*1024*1024),(resource.RLIMIT_CPU,1),
                       (resource.RLIMIT_FSIZE,131072),(resource.RLIMIT_NOFILE,32),
                       (resource.RLIMIT_NPROC,0),(resource.RLIMIT_CORE,0)]:
        resource.setrlimit(kind,(limit,limit))
    return {"landlock_abi":abi,"no_new_privs":True,"seccomp":True,
            "memory_limit_bytes":128*1024*1024,"cpu_limit_s":1,"file_limit_bytes":131072,
            "filesystem_creation":False,"network_sockets":False,"exec_or_fork":False}
