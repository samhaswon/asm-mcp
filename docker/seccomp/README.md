# Bubblewrap seccomp profile

`default.json` is based on Docker's upstream default seccomp profile at
[moby/profiles](https://github.com/moby/profiles/blob/a0fa70805f742f7da15b367770d802ea2a86c68b/seccomp/default.json),
commit `a0fa70805f742f7da15b367770d802ea2a86c68b` (Apache-2.0). The upstream
profile is retained and adds only `clone`, `unshare`, `mount`, `umount2`, and
`pivot_root` for Bubblewrap's nested tool sandbox. Runtime capability dropping
remains the container's responsibility; run this profile with `--cap-drop ALL`.

The upstream license text is in [LICENSE](LICENSE).
