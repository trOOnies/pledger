"""yaml_edit.py: the fields of the accounts, and editing the YAMLs in place."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

import yaml

from pledger.enums import AccountCheck, InterestFrequency
from pledger.models import INTEREST_FREQUENCY
from pledger.web.store.common import _check_description, _parse_amount

if TYPE_CHECKING:
    from pledger.web.store.snapshot import Snapshot


def _account_fields(
    snapshot: Snapshot,
    description: str,
    initial_amount: str | float,
    currency: str,
    is_liquid: bool,
    initial_date: str,
    checks: Sequence[str],
    interest_frequency: str = "",
) -> dict:
    """
    The fields of an account in the accounts YAML, validated: without a currency, it is
    in the base currency; without an initial date, or with the Monday of the initial
    week (see Snapshot.initial_week), it has none (it starts on that one). Its `checks` are AccountCheck values.
    Its `interest_frequency` (an InterestFrequency value) is only written if set: without one, it has no interest on money.
    """
    description = _check_description(description, "account")
    currency = currency.strip() or snapshot.base_currency.name
    if currency not in snapshot.currencies:
        raise ValueError(f"Unknown currency: {currency!r}")
    if not str(initial_amount).strip():
        raise ValueError("The initial amount is required")
    amount = _parse_amount(initial_amount, "initial amount")
    fields = {
        "description": description,
        "currency": currency,
        "is_liquid": bool(is_liquid),
        "initial_amount": amount,
    }
    if initial_date.strip():
        try:
            date = dt.date.fromisoformat(initial_date.strip())
        except ValueError:
            raise ValueError(f"Invalid initial date: {initial_date!r}") from None
        week = snapshot.initial_week
        if week is not None and date != week.start and date <= week.end:
            raise ValueError(
                f"The initial date must be after the initial week ({week.start} to {week.end}), "
                "or left empty to start on it"
            )
        if week is None or date != week.start:
            fields["initial_date"] = date
    try:
        checks = [AccountCheck(c) for c in checks]
    except ValueError:
        raise ValueError(f"Invalid checks: {list(checks)}") from None
    if len(set(checks)) != len(checks):
        raise ValueError(f"Repeated checks: {[c.value for c in checks]}")
    if checks:
        fields["checks"] = [c.value for c in checks]
    if interest_frequency.strip():
        try:
            fields[INTEREST_FREQUENCY] = InterestFrequency(interest_frequency.strip()).value
        except ValueError:
            raise ValueError(f"Invalid interest frequency: {interest_frequency!r}") from None
    return fields


def _is_content(line: str) -> bool:
    return bool(line.strip()) and not line.lstrip().startswith("#")


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip())


def _key_of(line: str):
    """The key of a line of a mapping, None if it isn't one."""
    try:
        parsed = yaml.safe_load(line.strip())
    except yaml.YAMLError:
        return None
    return next(iter(parsed)) if isinstance(parsed, dict) and len(parsed) == 1 else None


def _set_yaml_list(text: str, name: str, key: str, values: Sequence[str] | None) -> str:
    """
    Return `text` with the list at `key` of the top-level mapping `name` set to `values`,
    or without that key if None. Only the lines of the key change: it stays where it is,
    or is added as the first one of the mapping.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)
    by_hand = ValueError(f"Cannot set the {key} of {name!r}; edit the file by hand")
    head = next((i for i, line in enumerate(lines) if _is_content(line) and not _indent_of(line) and _key_of(line) == name), None)
    if head is None:
        raise by_hand
    hi = next((i for i in range(head + 1, len(lines)) if _is_content(lines[i]) and not _indent_of(lines[i])), len(lines))
    children = [i for i in range(head + 1, hi) if _is_content(lines[i])]
    had_key = key in ((yaml.safe_load(text) or {}).get(name) or {})
    if not children:
        if had_key:  # in the flow style, on the line of the name
            raise by_hand
        return text if values is None else _insert_yaml_entry(text, (name,), key, list(values))
    indent = _indent_of(lines[children[0]])
    new = [] if values is None else _yaml_entry(key, list(values), indent, 2)
    if not had_key:
        lines[children[0]:children[0]] = new
        return newline.join(lines)
    start = next((i for i in children if _indent_of(lines[i]) == indent and _key_of(lines[i]) == key), None)
    if start is None:
        raise by_hand
    end = start + 1
    for i in children:
        if i <= start:
            continue
        # The items of a list can be at the indentation of its key
        if _indent_of(lines[i]) <= indent and not lines[i].lstrip().startswith("-"):
            break
        end = i + 1
    lines[start:end] = new
    return newline.join(lines)


def _set_yaml_key(text: str, path: tuple[str, ...], key: str, value: float | str | None, scalar_key: str) -> str:
    """
    Return `text` with the `key` of the entry at `path` (see _replace_yaml_entry) set to a
    scalar `value`, or without it if None. An entry that is just a scalar becomes a mapping
    with it at `scalar_key`. Only the lines of the key change, or that of such an entry.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)
    head, indent, lo, hi, step = None, 0, 0, len(lines), 2
    for part in path:
        children = [i for i in range(lo, hi) if _is_content(lines[i])]
        child_indent = _indent_of(lines[children[0]]) if children else 0
        head = next((i for i in children if _indent_of(lines[i]) == child_indent and str(_key_of(lines[i])) == part), None)
        if head is None:
            raise ValueError(f"{part!r} not found; edit the file by hand")
        step, indent, lo = child_indent - indent or 2, child_indent, head + 1
        hi = next((i for i in range(lo, hi) if _is_content(lines[i]) and _indent_of(lines[i]) <= indent), hi)
    body = [i for i in range(lo, hi) if _is_content(lines[i])]
    name, entry = next(iter(yaml.safe_load("\n".join(line[indent:] for line in lines[head:hi])).items()))
    if not body:  # on a single line: a scalar, or a mapping in the flow style
        entry = dict(entry) if isinstance(entry, dict) else {scalar_key: entry}
        entry.pop(key, None)
        if value is not None:
            entry[key] = value
        new = _yaml_entry(name, entry, indent, step)
        comment = re.search(r"\s+#.*$", lines[head])
        lines[head:head + 1] = [new[0] + (comment[0] if comment else ""), *new[1:]]
        return newline.join(lines)
    own = _indent_of(lines[body[0]])
    found = next((i for i in body if _indent_of(lines[i]) == own and _key_of(lines[i]) == key), None)
    new = [] if value is None else _yaml_entry(key, value, own, step)
    if found is not None:
        lines[found:found + 1] = new
    else:
        lines[body[-1] + 1:body[-1] + 1] = new
    return newline.join(lines)


def _replace_yaml_entry(text: str, path: tuple[str, ...], update: Callable[[dict], dict]) -> str:
    """
    Return `text` with the mapping at `path`, a path of keys from the top level (e.g.
    `("asset", "Bank")`), replaced by `update` of it, as text, so the rest of the file
    is left as is. The comments within the entry are lost.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)

    head, indent, lo, hi = None, 0, 0, len(lines)
    for key in path:
        children = [i for i in range(lo, hi) if _is_content(lines[i])]
        if not children:
            raise ValueError(f"{key!r} not found; edit the file by hand")
        indent = _indent_of(lines[children[0]])
        head = next((i for i in children if _indent_of(lines[i]) == indent and _key_of(lines[i]) == key), None)
        if head is None:
            raise ValueError(f"{key!r} not found; edit the file by hand")
        lo = head + 1
        hi = next((i for i in range(lo, hi) if _is_content(lines[i]) and _indent_of(lines[i]) <= indent), hi)

    body = [i for i in range(head, hi) if _is_content(lines[i])]
    end = body[-1] + 1
    entry = yaml.safe_load("\n".join(line[indent:] for line in lines[head:end]))[path[-1]]
    if not isinstance(entry, dict):
        raise ValueError(f"{path[-1]!r} is not a mapping; edit the file by hand")  # noqa: TRY004 (a bad config value)
    step = _indent_of(lines[body[1]]) - indent if len(body) > 1 else 2
    lines[head:end] = _yaml_entry(path[-1], update(entry), indent, step)
    return newline.join(lines)


def _insert_yaml_entry(text: str, section: tuple[str, ...], name: str, fields: dict | list) -> str:
    """
    Return `text` with `name: fields` appended to the mapping at `section`, a path
    of keys from the top level (e.g. `("result_types", "Op", "base_movements", "loss")`).
    Missing keys along the path are created at the end of their parent.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)

    # The block of the current key: its header line, indent and child lines [lo, hi).
    head, head_indent, lo, hi = None, -1, 0, len(lines)
    step = None  # indentation step, taken from the file
    for depth, key in enumerate(section):
        children = [i for i in range(lo, hi) if _is_content(lines[i])]
        child_indent = _indent_of(lines[children[0]]) if children else None
        if child_indent is not None and head is not None:
            step = step or child_indent - head_indent
        if child_indent is None:
            child_indent = head_indent + (step or 2) if head is not None else 0

        # An empty section (null, ~ or {}) is a header too, emptied of its value
        header = re.compile(rf"^( {{{child_indent}}}{re.escape(key)}:)\s*(?:null|~|\{{\}})?\s*(#.*)?$")
        found = next((i for i in children if header.match(lines[i])), None)
        if found is not None:
            match = header.match(lines[found])
            lines[found] = match[1] + (f" {match[2]}" if match[2] else "")
        if found is None:
            if any(lines[i].lstrip().startswith(f"{key}:") and _indent_of(lines[i]) == child_indent
                   for i in children):
                raise ValueError(f"Cannot add to the {key!r} section; edit the file by hand")
            # Append the missing key (and the rest of the path) after the block.
            at = (children[-1] + 1) if children else lo
            if head is None:
                while lines and not lines[-1].strip():
                    lines.pop()
                at = len(lines)
            unit = step or 2
            new = [
                " " * (child_indent + unit * j) + f"{k}:"
                for j, k in enumerate(section[depth:])
            ]
            entry_indent = child_indent + unit * len(new)
            new += _yaml_entry(name, fields, entry_indent, unit)
            lines[at:at] = new + ([""] if head is None else [])
            return newline.join(lines)

        head, head_indent = found, child_indent
        lo = found + 1
        hi = next(
            (i for i in range(lo, hi) if _is_content(lines[i]) and _indent_of(lines[i]) <= head_indent),
            hi,
        )

    # Insert after the last content line of the section.
    children = [i for i in range(lo, hi) if _is_content(lines[i])]
    if children:
        entry_indent = _indent_of(lines[children[0]])
        step = step or entry_indent - head_indent
        at = children[-1] + 1
    else:
        step = step or 2
        entry_indent = head_indent + step
        at = head + 1
    lines[at:at] = _yaml_entry(name, fields, entry_indent, step)
    return newline.join(lines)


def _yaml_entry(name: str, fields: dict | list | float | str, indent: int, step: int) -> list[str]:
    dumped = yaml.safe_dump(
        {name: fields}, sort_keys=False, allow_unicode=True,
        default_flow_style=False, indent=step, width=10**9,
    )
    return [" " * indent + line for line in dumped.splitlines()]
