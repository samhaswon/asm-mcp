"""Trusted entry point inside the sandbox. Its arguments come from ToolRunner."""

import os
from pathlib import Path
import resource
import shutil
import stat
import struct
import subprocess
import sys


def main() -> int:
    """
    Set hard resource limits, run the tool and stream any requested artifacts.

    :return: Tool exit status.
    """
    memory, processes, cpu, file_size, output_count = map(int, sys.argv[1:6])
    outputs = sys.argv[6:6 + output_count]
    command = sys.argv[6 + output_count:]
    for limit, value in (
        (resource.RLIMIT_AS, memory), (resource.RLIMIT_NPROC, processes),
        (resource.RLIMIT_CPU, cpu), (resource.RLIMIT_FSIZE, file_size),
        (resource.RLIMIT_NOFILE, 64), (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(limit, (value, value))
    for path in Path("/inputs").iterdir():
        if path.is_file() and not path.is_symlink():
            shutil.copyfile(path, Path(path.name))

    if not outputs:
        os.execv(command[0], command)
    completed = subprocess.run(command, check=False)
    if completed.returncode:
        return completed.returncode if completed.returncode >= 0 else 128 - completed.returncode

    sizes = []
    for name in outputs:
        fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as artifact:
            info = os.fstat(artifact.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > file_size:
                raise ValueError(f"invalid sandbox output {name!r}")
            data = artifact.read(info.st_size + 1)
            if len(data) != info.st_size:
                raise ValueError(f"sandbox output {name!r} changed size")
            sys.stdout.buffer.write(data)
            sizes.append(len(data))
    sys.stdout.buffer.write(struct.pack(f"!{len(sizes)}Q", *sizes))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        print(f"tool sandbox: {error}", file=sys.stderr)
        sys.exit(125)
