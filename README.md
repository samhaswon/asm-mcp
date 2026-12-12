# ASM-MCP

ASM-MCP is an offline x86-64 reference, compilation, and static analysis library
with a command-line interface. It queries local Intel Intrinsics Guide and
uops.info data, compiles C and C++, assembles and disassembles x86-64 code, and
models instruction sequences on selected CPUs with LLVM MCA.

Obtain the [Intel Intrinsics Guide XML](https://www.intel.com/content/www/us/en/content-details/778560/intel-intrinsics-guide-download.html)
and the [uops.info XML](https://uops.info/xml.html) from their respective sources.
See [third-party notices](THIRD_PARTY_NOTICES.md) for dataset terms and attribution.
All reference queries run against local SQLite with FTS5.

## Install

### Docker Compose

To run the MCP server with both reference datasets, use an x86-64 Linux Docker
host with BuildKit and Docker Compose 2.17 or newer. Load the supplied AppArmor
profile once, then download the datasets and start the service from the checkout.
See the [Docker setup guide](docker/README.md#docker-deployment) for the host setup.

```sh
./docker/download-data.sh
docker compose up --build -d
```

Point your MCP client at `http://127.0.0.1:8080/mcp` using Streamable HTTP.
See [MCP deployment](docs/deployment.md) for client configuration and authentication.

### Python

For the CLI and Python library, install the project from a checkout using
Python 3.11 or newer.

```sh
python -m pip install .
```

This installs the `asm-mcp` command. Reference queries require Python with
SQLite FTS5. The native tool commands require an x86-64 Linux installation with
a Debian-style system toolchain, Bubblewrap at `/usr/bin/bwrap`, libseccomp,
and user namespaces enabled. On Ubuntu 24.04 the package names are
`bubblewrap`, `libseccomp2`, `gcc`, `g++`, `clang-18`, and `llvm-18`.
The tested versions are LLVM/Clang 18.1.3,
GCC 12 and 13, and Bubblewrap 0.9.0.

`asm-mcp toolchain list` reports the installed executables and their exact
version banners. `asm-mcp toolchain targets` reports the CPU and ISA names
advertised by the installed LLVM MC. Individual compiler and MCA calls
validate the selected CPU against their own backend.

## Build the local reference database

Provide one or both source files when building a database snapshot:

```sh
asm-mcp --database data/reference.sqlite3 data build \
  --intel ./intel-intrinsics.xml --uops ./uops.xml
```

The `data build` command replaces the database with a snapshot. Pass both
sources together when both datasets should be present; running it again with
only one source creates a snapshot containing only that source. The build date records when ASM-MCP acquires the supplied local file.
Open readers retain their current snapshot until they reopen the database.
The importer version tracks how snapshot data is produced independently of the
application version. Rebuild snapshots created before importer 0.1.2 to pick up
structured named uops.info execution resources and the unrolled throughput fallback.

The input sources are validated and imported into a local database. Optional
SHA-256 values can be supplied using `--intel-sha256` and `--uops-sha256`.
Inspect recorded source metadata with:

```sh
asm-mcp --database data/reference.sqlite3 data status
asm-mcp data validate intel ./intel-intrinsics.xml
```

The default database path is `data/reference.sqlite3`. Set
`ASM_MCP_DATABASE` or pass `--database` to select another path. Place global options such as
`--database` and `--json` before the command.

## Query references

```sh
asm-mcp --database data/reference.sqlite3 intrinsic get _mm256_add_epi32
asm-mcp --database data/reference.sqlite3 intrinsic search add --isa-extension AVX2
asm-mcp --database data/reference.sqlite3 instruction search vaddps
asm-mcp --database data/reference.sqlite3 instruction get VADDPS_YMMqq_YMMqq_YMMqq
asm-mcp --database data/reference.sqlite3 performance get vaddps --cpu skylake
asm-mcp --database data/reference.sqlite3 microarchitectures
```

Add `--json` for machine-oriented JSON output. Search commands accept
`--limit` and `--offset` for pagination. Instruction identifiers are
source-derived stable identifiers. A mnemonic lookup can return multiple forms.
Intrinsic names with several source variants return those variants, each with its
own ID. Mappings include the candidate IDs and their resolution status.

Performance queries use uops.info and return separate hardware measurements and
IACA results for the requested microarchitecture. Intel imports cover the
Guide's `data-latest.xml`, including performance fields embedded in that XML. An empty performance list means the source has
no data for that form and CPU. The `microarchitectures` command lists available
CPU names and supported aliases.

Commands return a nonzero status and write errors to standard error when the
database, dataset, or requested reference is unavailable.

## Compile, inspect and analyze code

```sh
asm-mcp compile kernel.c --compiler clang --cpu skylake --emit all --output kernel.o
asm-mcp compile kernel.cpp --compiler g++ --standard c++20 --emit assembly
asm-mcp disassemble kernel.o --format elf
asm-mcp inspect kernel.o
asm-mcp census kernel.o --format elf
asm-mcp assemble kernel.s --syntax intel --output assembled.o
asm-mcp analyze kernel.s --cpu skylake --include timeline
asm-mcp compare assembly original.s revised.s --analyze-cpu skylake
asm-mcp compare compilers kernel.c --compiler gcc --compiler clang --analyze-cpu znver3
asm-mcp compare compilers kernel.c --compiler gcc --compiler gcc --compiler-version 12 --compiler-version 13
```

The compiler accepts self-contained C and C++ with relative angle-bracket
system includes such as `<immintrin.h>`. Use the assembly command for inline
assembly snippets. LLVM MC accepts Intel and AT&T syntax with a restricted
set of assembler directives. Use `#` or `//` for assembly comments.
Use `encode` with a single instruction and `decode` with one instruction's raw
bytes. Use `disassemble --offset` to set a base address for raw bytes. Binary
fields in JSON are hexadecimal strings. An explicit `--output` writes an
artifact to disk.

The native tools run as bounded subprocesses in private Bubblewrap namespaces
with read-only runtime files, a private temporary filesystem, and separate
network and process namespaces. The subprocess runner limits input, output,
memory, CPU time, process count, and scratch space. Generated code is returned
as assembly, object bytes, or static analysis data.

MCA reports scheduling estimates for the selected CPU. Its simulated cycles
and throughput are distinct from the measurements returned by `performance
get`. LLVM 18 returns timeline and dispatch statistics as JSON. Its optional
bottleneck and scheduler reports are available as labeled text.
`census --reference` uses the configured reference database to resolve
instruction forms where the decoded inputs identify a unique candidate.

## Serve over MCP

Install the server extra with `python -m pip install '.[mcp]'` and start
`asm-mcp serve --transport streamable-http`. The default endpoint is
`http://127.0.0.1:8080/mcp`. See [MCP deployment](docs/deployment.md) for the
initialized Docker image, authentication, limits, and Codex configuration.

## Python API

The top-level `asm_mcp` package exports the reference database, dataset
builders, tool discovery, compilation, assembly, encoding, disassembly,
object inspection, census, MCA, and comparisons. Pass a `ToolRunner` configured
with `ToolLimits` to a tool function to customize subprocess limits. The library
keeps binary artifacts as `bytes` and returns other data as structured
dictionaries and lists.

Run the tests from the checkout with
`PYTHONPATH=src python -m unittest discover -s tests`. The suite uses synthetic
fixtures and exercises the native tools where they are available.

## License

Original project code and documentation are licensed under the MIT License.
Imported third-party datasets retain their own licensing terms.
