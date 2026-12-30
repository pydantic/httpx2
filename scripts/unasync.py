#!venv/bin/python
import os
import re
import sys
from pprint import pprint

SUBS = [
    (
        "from .._backends.auto import AutoBackend",
        "from .._backends.sync import SyncBackend",
    ),
    ("import trio as concurrency", "from tests.httpcore2 import concurrency"),
    ("AsyncIterator", "Iterator"),
    ("Async([A-Z][A-Za-z0-9_]*)", r"\2"),
    ("async def", "def"),
    ("async with", "with"),
    ("async for", "for"),
    ("await ", ""),
    ("handle_async_request", "handle_request"),
    ("aclose", "close"),
    ("aiter_stream", "iter_stream"),
    ("aread", "read"),
    ("asynccontextmanager", "contextmanager"),
    ("safe_async_iterate", "safe_iterate"),
    ("__aenter__", "__enter__"),
    ("__aexit__", "__exit__"),
    ("__aiter__", "__iter__"),
    ("@pytest.mark.anyio", ""),
    ("@pytest.mark.trio", ""),
    ("AutoBackend", "SyncBackend"),
]
COMPILED_SUBS = [(re.compile(r"(^|\b)" + regex + r"($|\b)"), repl) for regex, repl in SUBS]

USED_SUBS = set()


def unasync_line(line):
    for index, (regex, repl) in enumerate(COMPILED_SUBS):
        old_line = line
        line = re.sub(regex, repl, line)
        if old_line != line:
            USED_SUBS.add(index)
    return dedupe_import_names(line)


IMPORT_FROM_RE = re.compile(r"^(\s*from \S+ import )([^()#]+?)(\s*)$")


def dedupe_import_names(line):
    # e.g. `from collections.abc import AsyncIterable, Iterable` becomes
    # `from collections.abc import Iterable, Iterable`; drop the duplicate.
    match = IMPORT_FROM_RE.match(line)
    if match is None:
        return line
    prefix, names, suffix = match.groups()
    unique_names = list(dict.fromkeys(name.strip() for name in names.split(",")))
    return prefix + ", ".join(unique_names) + suffix


def unasync_lines(in_file):
    for in_line in in_file:
        out_line = unasync_line(in_line)
        # Drop a line left empty by a substitution, such as `@pytest.mark.anyio`.
        if out_line.strip() or not in_line.strip():
            yield in_line, out_line


def unasync_file(in_path, out_path):
    with open(in_path) as in_file:
        with open(out_path, "w", newline="") as out_file:
            for _, line in unasync_lines(in_file):
                out_file.write(line)


def unasync_file_check(in_path, out_path):
    with open(in_path) as in_file:
        with open(out_path) as out_file:
            for (in_line, expected), out_line in zip(unasync_lines(in_file), out_file, strict=True):
                if out_line != expected:
                    print(f"unasync mismatch between {in_path!r} and {out_path!r}")
                    print(f"Async code:         {in_line!r}")
                    print(f"Expected sync code: {expected!r}")
                    print(f"Actual sync code:   {out_line!r}")
                    sys.exit(1)


def unasync_dir(in_dir, out_dir, check_only=False):
    for dirpath, _dirnames, filenames in os.walk(in_dir):
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            rel_dir = os.path.relpath(dirpath, in_dir)
            in_path = os.path.normpath(os.path.join(in_dir, rel_dir, filename))
            out_path = os.path.normpath(os.path.join(out_dir, rel_dir, filename))
            print(in_path, "->", out_path)
            if check_only:
                unasync_file_check(in_path, out_path)
            else:
                unasync_file(in_path, out_path)


def main():
    check_only = "--check" in sys.argv
    unasync_dir(
        "src/httpcore2/httpcore2/_async",
        "src/httpcore2/httpcore2/_sync",
        check_only=check_only,
    )
    unasync_dir(
        "tests/httpcore2/_async",
        "tests/httpcore2/_sync",
        check_only=check_only,
    )

    if len(USED_SUBS) != len(SUBS):
        unused_subs = [SUBS[i] for i in range(len(SUBS)) if i not in USED_SUBS]

        print("These patterns were not used:")
        pprint(unused_subs)
        exit(1)


if __name__ == "__main__":
    main()
