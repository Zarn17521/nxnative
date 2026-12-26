#!/usr/bin/env python3
"""Convert Myanmar Unicode translation text to Zawgyi without touching MSBT markup.

This is an isolated experimental text-encoding stage only.
The output is intended for private game-font experiments, not public artifacts. It does not build or modify
Nintendo RFNT/BFFNT files. The Zawgyi font binary must be supplied separately
for private font-atlas experiments and must not be committed without a license.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from burmese_tools import tools

PROTECTED_RE = re.compile(
    r"⟦[^⟧]*⟧|%(?:\d+\$)?[-+#0 ]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[sdif]|\{\d+\}"
)

# CLDR's Unicode -> Zawgyi transform maps Myanmar U+103F to Zawgyi U+1086.
# burmese-tools 0.1.2 can leave U+103F unchanged, but Zawgyi-One fonts expect U+1086.
# The pinned Zawgyi-One font has no U+1093 (alternate stacked BHA, e.g. in ကမ္ဘာ); U+107B is the same letter.
ZAWGYI_CODEPOINT_REMAP = {0x103F: 0x1086, 0x1093: 0x107B}


def _convert_span(value: str) -> str:
    converted = tools.uni2zaw(value)
    return "".join(
        chr(ZAWGYI_CODEPOINT_REMAP.get(ord(ch), ord(ch)))
        for ch in converted
    )


def unicode_to_zawgyi(text: str) -> str:
    """Convert only text spans; preserve control tags and formatting placeholders."""
    output = []
    position = 0
    for match in PROTECTED_RE.finditer(text):
        output.append(_convert_span(text[position:match.start()]))
        output.append(match.group(0))
        position = match.end()
    output.append(_convert_span(text[position:]))
    converted = "".join(output)
    if PROTECTED_RE.findall(text) != PROTECTED_RE.findall(converted):
        raise ValueError("MSBT control tags or formatting placeholders changed")
    return converted


def convert_jsonl(source_path: Path, output_path: Path) -> dict:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    records = converted_records = converted_chars = 0
    with source_path.open(encoding="utf-8") as source, output_path.open(
        "w", encoding="utf-8"
    ) as target:
        for line_no, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{source_path}:{line_no}: invalid JSON") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{source_path}:{line_no}: record must be an object")
            text = row.get("translation_text")
            if not isinstance(text, str):
                raise ValueError(
                    f"{source_path}:{line_no}: missing string translation_text"
                )
            converted = unicode_to_zawgyi(text)
            if converted != text:
                converted_records += 1
                converted_chars += len(text)
            row["translation_text"] = converted
            target.write(json.dumps(row, ensure_ascii=False) + "\n")
            records += 1
    return {
        "schema_version": 1,
        "status": "PASS",
        "records": records,
        "records_changed": converted_records,
        "source_characters_in_changed_records": converted_chars,
        "encoding": "Zawgyi",
        "control_tags_and_placeholders_preserved": True,
        "text_output_is_private": True,
        "font_binary_embedded": False,
    }


def self_test() -> None:
    sample = (
        "ကန္တာရ {0} %s "
        "⟦CTRL:0:3:0000⟧မင်္ဂလာပါ⟦CTRL:0:3:ffff⟧"
    )
    converted = unicode_to_zawgyi(sample)
    assert "{0}" in converted and "%s" in converted
    assert "⟦CTRL:0:3:0000⟧" in converted
    assert "⟦CTRL:0:3:ffff⟧" in converted
    assert PROTECTED_RE.findall(sample) == PROTECTED_RE.findall(converted)
    assert tools.zaw2uni(tools.uni2zaw("ကန္တာရ")) == "ကန္တာရ"
    assert unicode_to_zawgyi("\u103F") == "\u1086"
    assert "\u1093" not in unicode_to_zawgyi("ကမ္ဘာ")
    protected_rare = "⟦CTRL:\u103F⟧"
    assert unicode_to_zawgyi(protected_rare) == protected_rare
    print("ZAWGYI_U103F_TO_U1086_CLDR_REMAP=PASS")
    print("SKYWARD_MYANMAR_UNICODE_TO_ZAWGYI_SELF_TEST=PASS")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not args.input or not args.output or not args.report:
        parser.error("--input, --output and --report are required")
    report = convert_jsonl(args.input, args.output)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
