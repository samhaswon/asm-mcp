"""Minimal bindings for building inherited Linux syscall filters."""

from contextlib import contextmanager
import ctypes
import errno
import os
from collections.abc import Iterator

ALLOW = 0x7FFF0000
DENY = 0x00050000 | errno.EPERM
UNAVAILABLE = 0x00050000 | errno.ENOSYS
NOT_EQUAL = 1
EQUAL = 4
GREATER_THAN = 6
MASKED_EQUAL = 7
_THREAD_SYNC = 4


class Comparison(ctypes.Structure):
    _fields_ = [
        ("arg", ctypes.c_uint), ("op", ctypes.c_uint),
        ("datum_a", ctypes.c_uint64), ("datum_b", ctypes.c_uint64),
    ]


class Filter:
    def __init__(self, library: ctypes.CDLL, context: int):
        self._lib = library
        self._context = context

    def deny(self, name: bytes, *comparisons: Comparison, action: int = DENY) -> None:
        number = self._lib.seccomp_syscall_resolve_name(name)
        if number < 0:
            raise RuntimeError(f"libseccomp could not resolve {name.decode('ascii')}")
        args = (Comparison * len(comparisons))(*comparisons)
        if self._lib.seccomp_rule_add_array(self._context, action, number, len(comparisons), args):
            raise RuntimeError(f"could not restrict {name.decode('ascii')}")

    def load(self) -> None:
        if (self._lib.seccomp_attr_set(self._context, _THREAD_SYNC, 1)
                or self._lib.seccomp_load(self._context)):
            raise RuntimeError("could not install syscall filter")

    def export(self, descriptor: int) -> None:
        if self._lib.seccomp_export_bpf(self._context, descriptor):
            raise RuntimeError("could not export syscall filter")
        os.lseek(descriptor, 0, os.SEEK_SET)


@contextmanager
def syscall_filter() -> Iterator[Filter]:
    """
    Allocate a temporary libseccomp filter context.

    :return: Filter context for adding rules and loading or exporting them.
    """
    try:
        lib = ctypes.CDLL("libseccomp.so.2")
    except OSError as error:
        raise RuntimeError("ASM-MCP sandboxing requires libseccomp.so.2") from error
    lib.seccomp_init.argtypes = (ctypes.c_uint32,)
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_release.argtypes = (ctypes.c_void_p,)
    lib.seccomp_release.restype = None
    lib.seccomp_attr_set.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint32)
    lib.seccomp_load.argtypes = (ctypes.c_void_p,)
    lib.seccomp_export_bpf.argtypes = (ctypes.c_void_p, ctypes.c_int)
    lib.seccomp_syscall_resolve_name.argtypes = (ctypes.c_char_p,)
    lib.seccomp_rule_add_array.argtypes = (
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint,
        ctypes.POINTER(Comparison),
    )
    context = lib.seccomp_init(ALLOW)
    if not context:
        raise RuntimeError("could not initialize syscall filter")
    try:
        yield Filter(lib, context)
    finally:
        lib.seccomp_release(context)
