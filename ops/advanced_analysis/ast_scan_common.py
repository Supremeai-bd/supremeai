"""Shared scaffold for the ops/advanced_analysis AST detectors.

Both detectors (blocking_call_detector, bola_idor_detector) walked the same
tree with the same prune list, the same unparsable-file skip message, and the
same dotted-call-name reconstruction. That scaffold lives here exactly once;
each detector keeps its own visitor logic, messages, and CLI — output is
byte-identical to the pre-merge pair (characterization-verified).
"""

import ast
import os
import sys

# Directories pruned during every scan (virtualenvs, vendored code, tests).
PRUNE_DIRS = (".venv", "venv", "site-packages", "__pycache__", "tests", "examples")


def full_call_name(node):
    """Dotted name for a Name/Attribute chain (e.g. 'requests.get'); else None."""
    if isinstance(node, ast.Name):
        return node.id
    elif isinstance(node, ast.Attribute):
        base = full_call_name(node.value)
        if base:
            return f"{base}.{node.attr}"
        return node.attr
    return None


def scan_directory(directory, visitor_factory):
    """Walk `directory`, running visitor_factory(filepath) over each .py file.

    Returns True if any visitor reported an error (visitor.has_error).
    Warnings are printed by the visitors themselves; unparsable files are
    skipped with the same stderr line both detectors always emitted.
    """
    overall_error = False
    for root, dirs, files in os.walk(directory):
        # Prune virtual environments and test directories in-place
        dirs[:] = [d for d in dirs if d not in PRUNE_DIRS]
        for file in files:
            if not file.endswith(".py"):
                continue
            filepath = os.path.join(root, file)
            with open(filepath, encoding="utf-8") as f:
                try:
                    source = f.read()
                    tree = ast.parse(source, filename=filepath)
                    visitor = visitor_factory(filepath)
                    visitor.visit(tree)
                    if visitor.has_error:
                        overall_error = True
                except Exception as parse_error:
                    print(f"Skipping unparsable file {filepath}: {parse_error}", file=sys.stderr)
    return overall_error
