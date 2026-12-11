# Third-party notices

ASM-MCP's MIT license covers its original code, schema, documentation, and synthetic fixtures.
Local datasets and the components supplied by the Python installation retain their own terms.

| Component | Purpose | Terms and source |
| --- | --- | --- |
| Python | Runtime and standard library | [Python Software Foundation license](https://docs.python.org/3/license.html) |
| SQLite with FTS5 | Database through Python's sqlite3 module | [SQLite is in the public domain](https://sqlite.org/copyright.html) |
| LLVM and Clang | Assembly, disassembly, object inspection, C/C++ compilation and static analysis | [Apache 2.0 with LLVM exceptions](https://llvm.org/LICENSE.txt) |
| GCC | C/C++ compilation | [GPLv3 or later](https://gcc.gnu.org/onlinedocs/gcc/Copying.html) |
| GNU binutils | GNU assembler invoked by GCC | [GPLv3 or later](https://www.gnu.org/software/binutils/) |
| Bubblewrap | Linux process and filesystem isolation | [LGPL-2.0-or-later](https://github.com/containers/bubblewrap/blob/main/COPYING) |
| Python MCP SDK | Streamable HTTP and stdio protocol implementation | [MIT license](https://github.com/modelcontextprotocol/python-sdk/blob/main/LICENSE) |
| libseccomp | Linux syscall filter for server egress restrictions | [LGPL-2.1-only](https://github.com/seccomp/libseccomp/blob/main/LICENSE) |
| setuptools | Python package build backend | [MIT license](https://github.com/pypa/setuptools/blob/main/LICENSE) |
| Intel Intrinsics Guide | Operator-supplied reference XML | Review the terms accompanying the [Intel download](https://www.intel.com/content/www/us/en/content-details/778560/intel-intrinsics-guide-download.html) and the [Intel terms of use](https://www.intel.com/content/www/us/en/legal/terms-of-use.html). |
| uops.info | Operator-supplied instruction and performance XML | [uops.info XML and attribution information](https://uops.info/xml.html). The source credits Intel XED for operand information. |

The repository and Python package distribute synthetic test data only. Phase 1 has no automatic
dataset acquisition. Obtain XML from the respective source and review its terms before use or
redistribution. Redistribution permission for the Intel and uops.info datasets has not been
established. This also applies to database snapshots built from those datasets. Keep the source
attribution with any use covered by those terms. ASM-MCP records the source, version information
when available, and source checksum in each imported manifest.

The Python distribution invokes system-installed native tools as separate processes.
Operators distributing those tools in their own container must satisfy the terms
of the versions included in that container.
