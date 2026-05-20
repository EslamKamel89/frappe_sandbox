import argparse
import datetime
import fnmatch
from pathlib import Path

# ─── Config Defaults ──────────────────────────────────────────────────────────
# All values can be overridden via CLI arguments (see --help).

OUTPUT_FILE = "docs.txt"  # --output / -o
TREE_STYLE = "dict"  # --style        "dict" | "tree"
OUTPUT_FORMAT = "markdown"  # --format       "plain" | "markdown"
MAX_FILE_KB = None  # --max-file-kb  int in KB, None = no limit
MAX_TOKENS = None  # --max-tokens   int, None = no warning
PATH_PREFIX = ""  # --prefix       prepended to every file path in output


# Language identifiers for markdown code fences (extension → language)
LANG_MAP = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".jsx": "jsx",
    ".html": "html",
    ".css": "css",
    ".scss": "scss",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "zsh",
    ".fish": "fish",
    ".ps1": "powershell",
    ".sql": "sql",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".kt": "kotlin",
    ".swift": "swift",
    ".c": "c",
    ".cpp": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".php": "php",
    ".rb": "ruby",
    ".lua": "lua",
    ".r": "r",
    ".dart": "dart",
    ".xml": "xml",
    ".ini": "ini",
    ".cfg": "ini",
    ".tf": "hcl",
    ".vue": "vue",
    ".env": "bash",
    ".dockerfile": "dockerfile",
}

SEPARATOR = "#" * 80
FOOTER = "=" * 80


# ─── CLI ──────────────────────────────────────────────────────────────────────


def parse_args():
    """Parse CLI arguments. All flags are optional; constants above are the defaults."""
    parser = argparse.ArgumentParser(
        description="Summarize a codebase into a single file for use as LLM context."
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        metavar="FILE",
        help=f"output file name (default: {OUTPUT_FILE})",
    )
    parser.add_argument(
        "--style",
        choices=["dict", "tree"],
        default=None,
        help=f"tree visualization style (default: {TREE_STYLE})",
    )
    parser.add_argument(
        "--format",
        choices=["plain", "markdown"],
        default=None,
        dest="fmt",
        help=f"output format (default: {OUTPUT_FORMAT})",
    )
    parser.add_argument(
        "--dir",
        default=None,
        metavar="PATH",
        help="root directory to scan (default: current directory)",
    )
    parser.add_argument(
        "--ext",
        nargs="+",
        default=None,
        metavar="EXT",
        help="only include files with these extensions, e.g. --ext py js ts",
    )
    parser.add_argument(
        "--exclude",
        nargs="+",
        default=None,
        metavar="PATTERN",
        help="extra ignore patterns on top of .gitignore/.llmignore",
    )
    parser.add_argument(
        "--max-file-kb",
        type=int,
        default=None,
        metavar="KB",
        help="truncate files larger than this size in KB (default: no limit)",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        metavar="N",
        help="warn when estimated token count exceeds this value (default: no warning)",
    )
    parser.add_argument(
        "--prefix",
        default=None,
        metavar="PREFIX",
        help="prepend this string to every file path in the output (default: none)",
    )
    parser.add_argument(
        "--clipboard",
        "-c",
        action="store_true",
        help="copy the output to clipboard after writing",
    )
    return parser.parse_args()


# ─── Gitignore Parsing ────────────────────────────────────────────────────────


def load_ignore_patterns(root: Path) -> list:
    """Read and return non-empty, non-comment lines from .gitignore and .llmignore."""
    patterns = []
    for filename in (".gitignore", ".llmignore"):
        ignore_path = root / filename
        if not ignore_path.is_file():
            continue
        with open(ignore_path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.rstrip("\n")
                if line and not line.startswith("#"):
                    patterns.append(line)
    return patterns


def _pattern_matches(rel_posix: str, name: str, parts: tuple, pattern: str) -> bool:
    """
    Check whether a single gitignore pattern matches a path.

    rel_posix : relative path as a forward-slash string  e.g. "src/foo/bar.py"
    name      : final path component                     e.g. "bar.py"
    parts     : all path components                      e.g. ("src", "foo", "bar.py")
    pattern   : one line from .gitignore
    """
    anchored = pattern.startswith("/")
    pattern = pattern.lstrip("/").rstrip("/")

    if "**" in pattern:
        return fnmatch.fnmatch(rel_posix, pattern.replace("**", "*"))

    if "/" in pattern:
        return fnmatch.fnmatch(rel_posix, pattern)

    if anchored:
        return fnmatch.fnmatch(name if len(parts) == 1 else parts[0], pattern)

    if fnmatch.fnmatch(name, pattern):
        return True
    for part in parts:
        if fnmatch.fnmatch(part, pattern):
            return True

    return False


def is_ignored(path: Path, root: Path, patterns: list) -> bool:
    """Return True if *path* should be excluded according to the pattern list."""
    relative = path.relative_to(root)
    rel_posix = relative.as_posix()
    name = relative.name
    parts = relative.parts

    ignored = False
    for raw_pattern in patterns:
        negated = raw_pattern.startswith("!")
        pattern = raw_pattern.lstrip("!")

        dir_only = pattern.endswith("/")
        if dir_only and path.is_file():
            continue

        if _pattern_matches(rel_posix, name, parts, pattern):
            ignored = not negated

    return ignored


# ─── File Collection ──────────────────────────────────────────────────────────


def collect_files(root: Path, patterns: list, extensions: list) -> list:
    """Walk *root* recursively, returning files that pass ignore and extension filters."""
    collected = []

    def walk(directory: Path):
        try:
            entries = sorted(directory.iterdir(), key=lambda p: (p.is_file(), p.name))
        except PermissionError:
            return

        for entry in entries:
            if is_ignored(entry, root, patterns):
                continue
            if entry.is_dir():
                walk(entry)
            elif entry.is_file():
                if extensions and entry.suffix.lstrip(".").lower() not in extensions:
                    continue
                collected.append(entry)

    walk(root)
    return collected


# ─── Binary Detection ─────────────────────────────────────────────────────────


def is_binary(path: Path) -> bool:
    """Return True if the file appears to be binary (contains null bytes)."""
    try:
        with open(path, "rb") as f:
            return b"\x00" in f.read(1024)
    except Exception:
        return False


# ─── Tree Visualization ───────────────────────────────────────────────────────


def build_tree(files: list, root: Path) -> dict:
    """Build a nested dict from the collected file list. Dirs map to dicts, files to None."""
    tree = {}
    for file_path in files:
        parts = file_path.relative_to(root).parts
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = None
    return tree


def render_tree_ascii(tree: dict, root_name: str) -> str:
    """Render a nested dict as a text tree (dirs before files, both sorted)."""
    lines = [f"{root_name}/"]

    def render_node(node: dict, prefix: str):
        dirs = sorted((k, v) for k, v in node.items() if v is not None)
        files = sorted((k, v) for k, v in node.items() if v is None)
        entries = dirs + files

        for i, (name, children) in enumerate(entries):
            is_last = i == len(entries) - 1
            connector = "└── " if is_last else "├── "
            extension = "    " if is_last else "│   "

            if children is not None:
                lines.append(f"{prefix}{connector}{name}/")
                render_node(children, prefix + extension)
            else:
                lines.append(f"{prefix}{connector}{name}")

    render_node(tree, "")
    return "\n".join(lines)


def render_tree_json(tree: dict, root_name: str) -> str:
    """Render a nested dict as a JSON object (dirs before files, both sorted)."""
    indent = "    "

    def render_node(node: dict, level: int) -> list:
        lines = []
        pad = indent * level

        dirs = sorted((k, v) for k, v in node.items() if v is not None)
        files = sorted((k, v) for k, v in node.items() if v is None)

        for name, children in dirs:
            lines.append(f'{pad}"{name}": {{')
            lines.extend(render_node(children, level + 1))
            lines.append(f"{pad}}},")

        for name, _ in files:
            lines.append(f'{pad}"{name}": null,')

        if lines:
            lines[-1] = lines[-1].rstrip(",")

        return lines

    lines = ["{"]
    lines.append(f'    "{root_name}": {{')
    lines.extend(render_node(tree, 2))
    lines.append("    }")
    lines.append("}")
    return "\n".join(lines)


def render_tree(tree: dict, root_name: str, style: str) -> str:
    """Render the tree using the given style ("dict" or "tree")."""
    if style == "tree":
        return render_tree_ascii(tree, root_name)
    return render_tree_json(tree, root_name)


# ─── Summary Writing ──────────────────────────────────────────────────────────


def read_file_content(path: Path, max_file_kb) -> str:
    """
    Read a file as text. Skips binary files and optionally truncates large files.
    Returns the content string (possibly with a truncation notice appended).
    """
    if is_binary(path):
        return "[Binary file — skipped]\n"

    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return f"[Could not read file: {exc}]\n"

    if max_file_kb is not None:
        max_chars = max_file_kb * 1024
        if len(content) > max_chars:
            original_lines = content.count("\n")
            content = content[:max_chars]
            shown_lines = content.count("\n")
            content += f"\n[File truncated: {original_lines:,} lines → {shown_lines:,} lines shown (--max-file-kb {max_file_kb})]\n"

    return content


def _file_header(relative_str: str, fmt: str, suffix: str) -> str:
    if fmt == "markdown":
        return f"## FILE: {relative_str}\n\n"
    return f"\n{SEPARATOR}\n### FILE: {relative_str} ###\n{SEPARATOR}\n\n"


def _file_footer(fmt: str) -> str:
    if fmt == "markdown":
        return "\n\n---\n\n"
    return f"\n{FOOTER}\n\n"


def _wrap_content(content: str, suffix: str, fmt: str) -> str:
    if fmt == "markdown":
        lang = LANG_MAP.get(suffix.lower(), "")
        return f"```{lang}\n{content}\n```"
    return content


def write_summary(
    files: list,
    root: Path,
    output_path: Path,
    style: str,
    fmt: str,
    max_file_kb,
    prefix: str,
) -> int:
    """
    Write tree + file contents into *output_path*.
    Returns total character count written (used for token estimation).
    """
    tree = build_tree(files, root)
    tree_text = render_tree(tree, root.name, style)
    total_chars = 0

    with open(output_path, "w", encoding="utf-8") as out:

        def w(text: str):
            nonlocal total_chars
            out.write(text)
            total_chars += len(text)

        # ── Tree section ──────────────────────────────────────────────────────
        if fmt == "markdown":
            w(f"# PROJECT STRUCTURE\n\n```\n{tree_text}\n```\n\n---\n\n")
        else:
            w(f"{SEPARATOR}\n### PROJECT STRUCTURE ###\n{SEPARATOR}\n\n")
            w(tree_text)
            w(f"\n\n{FOOTER}\n")

        # ── Source directory notice (only when prefix is set) ─────────────────
        if prefix:
            clean = prefix.rstrip("/")
            if fmt == "markdown":
                w(f"> **Source directory:** `{clean}`\n\n---\n\n")
            else:
                w(f"\n{SEPARATOR}\n### SOURCE DIRECTORY: {clean} ###\n{SEPARATOR}\n\n")

        # ── File contents ─────────────────────────────────────────────────────
        for file_path in files:
            relative_str = file_path.relative_to(root).as_posix()
            if prefix:
                relative_str = f"{prefix.rstrip('/')}/{relative_str}"
            content = read_file_content(file_path, max_file_kb)

            w(_file_header(relative_str, fmt, file_path.suffix))
            w(_wrap_content(content, file_path.suffix, fmt))
            w(_file_footer(fmt))

        # ── Stats block ───────────────────────────────────────────────────────
        total_kb = sum(f.stat().st_size for f in files) / 1024
        est_tokens = total_chars // 4
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if fmt == "markdown":
            stats = (
                f"## SUMMARY STATS\n\n"
                f"| | |\n|---|---|\n"
                f"| Total files | {len(files)} |\n"
                f"| Total size | {total_kb:,.1f} KB |\n"
                f"| Est. tokens | ~{est_tokens:,} |\n"
                f"| Generated | {timestamp} |\n"
            )
        else:
            stats = (
                f"{FOOTER}\n"
                f"### SUMMARY STATS ###\n"
                f"{'Total files':<16}: {len(files)}\n"
                f"{'Total size':<16}: {total_kb:,.1f} KB\n"
                f"{'Est. tokens':<16}: ~{est_tokens:,}\n"
                f"{'Generated':<16}: {timestamp}\n"
                f"{FOOTER}\n"
            )
        w(stats)

    return total_chars


# ─── Clipboard ────────────────────────────────────────────────────────────────


def copy_to_clipboard(text: str) -> bool:
    """Copy *text* to the system clipboard using tkinter. Returns True on success."""
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()  # keep clipboard alive after window closes on some platforms
        root.after(100, root.destroy)
        root.mainloop()
        return True
    except Exception as exc:
        print(f"Clipboard copy failed: {exc}")
        return False


# ─── Entry Point ──────────────────────────────────────────────────────────────


def main():
    args = parse_args()

    # Resolve values: CLI arg → constant default
    root = Path(args.dir).resolve() if args.dir else Path.cwd()
    output_name = args.output or OUTPUT_FILE
    style = args.style or TREE_STYLE
    fmt = args.fmt or OUTPUT_FORMAT
    max_file_kb = args.max_file_kb or MAX_FILE_KB
    max_tokens = args.max_tokens or MAX_TOKENS
    prefix = args.prefix if args.prefix is not None else PATH_PREFIX
    extensions = [e.lstrip(".").lower() for e in args.ext] if args.ext else []

    output_path = root / output_name

    patterns = load_ignore_patterns(root)
    patterns.append(output_name)  # never include the output file itself
    patterns.append(Path(__file__).name)  # never include this script itself
    if args.exclude:
        patterns.extend(args.exclude)

    files = collect_files(root, patterns, extensions)

    if not files:
        print("No files found.")
        return

    total_chars = write_summary(
        files, root, output_path, style, fmt, max_file_kb, prefix
    )
    est_tokens = total_chars // 4

    # Token budget warning
    if max_tokens and est_tokens > max_tokens:
        print(
            f"Warning: estimated {est_tokens:,} tokens exceeds --max-tokens {max_tokens:,}"
        )

    print(
        f"Done — {len(files)} file(s) | ~{est_tokens:,} tokens | saved to {output_name}"
    )

    if args.clipboard:
        text = output_path.read_text(encoding="utf-8")
        if copy_to_clipboard(text):
            print("Output copied to clipboard.")


if __name__ == "__main__":
    main()
