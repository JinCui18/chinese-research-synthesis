#!/usr/bin/env python3
"""Inventory text sources and flag encoding or integrity risks.

The script reads local text-like files only. It never rewrites source files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".html",
    ".htm",
    ".xml",
}

SUSPICIOUS_TOKENS = ("\ufffd", "锟斤拷", "锟", "Ã", "Â", "â€™", "â€œ", "â€")


def discover(paths: list[Path]) -> list[Path]:
    files: set[Path] = set()
    for path in paths:
        if path.is_file():
            files.add(path.resolve())
        elif path.is_dir():
            files.update(
                item.resolve()
                for item in path.rglob("*")
                if item.is_file() and item.suffix.lower() in TEXT_EXTENSIONS
            )
        else:
            raise FileNotFoundError(f"Path does not exist: {path}")
    return sorted(files, key=lambda item: str(item).casefold())


def text_score(text: str) -> tuple[int, int, int]:
    suspicious = sum(text.count(token) for token in SUSPICIOUS_TOKENS)
    controls = sum(ord(char) < 32 and char not in "\n\r\t" for char in text)
    cjk = sum("\u3400" <= char <= "\u9fff" for char in text)
    return (-suspicious, -controls, cjk)


def decode_bytes(data: bytes) -> tuple[str | None, str | None, list[str], list[str]]:
    warnings: list[str] = []
    if b"\x00" in data[:4096] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None, None, [], ["binary_or_unsupported_text"]

    bom_encodings = (
        (b"\xef\xbb\xbf", "utf-8-sig"),
        (b"\xff\xfe\x00\x00", "utf-32"),
        (b"\x00\x00\xfe\xff", "utf-32"),
        (b"\xff\xfe", "utf-16"),
        (b"\xfe\xff", "utf-16"),
    )
    for marker, encoding in bom_encodings:
        if data.startswith(marker):
            return data.decode(encoding, errors="strict"), encoding, [encoding], warnings

    try:
        return data.decode("utf-8", errors="strict"), "utf-8", ["utf-8"], warnings
    except UnicodeDecodeError:
        pass

    candidates: list[tuple[tuple[int, int, int], str, str]] = []
    for encoding in ("gb18030", "big5"):
        try:
            text = data.decode(encoding, errors="strict")
        except UnicodeDecodeError:
            continue
        candidates.append((text_score(text), encoding, text))

    if not candidates:
        return None, None, [], ["undecodable_with_supported_encodings"]

    candidates.sort(reverse=True)
    _, encoding, text = candidates[0]
    names = [candidate[1] for candidate in candidates]
    if len(candidates) > 1:
        warnings.append("ambiguous_legacy_encoding_check_manually")
    return text, encoding, names, warnings


def inspect(path: Path) -> dict[str, object]:
    data = path.read_bytes()
    text, encoding, candidates, warnings = decode_bytes(data)
    result: dict[str, object] = {
        "path": str(path),
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "encoding": encoding,
        "encoding_candidates": candidates,
        "warnings": warnings,
    }
    if text is None:
        return result

    suspicious = {token: text.count(token) for token in SUSPICIOUS_TOKENS if token in text}
    controls = sum(ord(char) < 32 and char not in "\n\r\t" for char in text)
    if suspicious:
        warnings.append("suspicious_mojibake_tokens")
    if controls:
        warnings.append("unexpected_control_characters")
    if not text.strip():
        warnings.append("empty_or_whitespace_only")

    result.update(
        {
            "characters": len(text),
            "lines": text.count("\n") + (1 if text else 0),
            "cjk_characters": sum("\u3400" <= char <= "\u9fff" for char in text),
            "suspicious_tokens": suspicious,
            "unexpected_control_characters": controls,
        }
    )
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inspect local text sources without modifying them."
    )
    parser.add_argument("paths", nargs="+", type=Path, help="Files or directories")
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        files = discover(args.paths)
    except (FileNotFoundError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    report = {
        "file_count": len(files),
        "files": [inspect(path) for path in files],
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)

    return 1 if any(item["warnings"] for item in report["files"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
