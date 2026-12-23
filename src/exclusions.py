"""Shared exclusion rules for the comparison, folder scanners and editor."""
import fnmatch
import re


# Existing unquoted entries are globs. Quoting makes a path literal, including
# semicolons and characters like [ ] that would have a special meaning in a glob.
_RULE = re.compile(r'\s*("(?:[^"]|"")*"|[^\s";][^;]*)?\s*(?:;|$)')


def split_rules(text):
    rules = []
    pos = 0
    while pos < len(text):
        match = _RULE.match(text, pos)
        if not match:
            raise ValueError('Check the double quotes in the exclusion list.')
        if match[1]:
            rules.append(match[1].strip())
        pos = match.end()
    return rules


def rule_value(rule):
    return rule[1:-1].replace('""', '"') if rule.startswith('"') else rule


def make_rule(value, exact):
    if not value.strip():
        raise ValueError('Enter a relative path or pattern.')
    if exact:
        path = value.replace('\\', '/')
        if any(part in ('', '.', '..') for part in path.split('/')) or re.match(r'^[A-Za-z]:/', path):
            raise ValueError('Use a path relative to the compared folders, such as Album/cover.jpg.')
        return '"' + path.replace('"', '""') + '"'
    value = value.strip()
    if ';' in value or value.startswith('"'):
        raise ValueError('Enter one pattern at a time. Use Exact path for names containing semicolons.')
    return value


def rule_key(rule):
    return rule.replace('\\', '/').casefold()


def exclusion_filter(rules):
    # Both scanners provide case-folded paths with forward slashes. Exact
    # selections use a single lookup per entry even for large exclusion lists.
    paths = set()
    patterns = []
    for rule in rules:
        key = rule_key(rule)
        if key.startswith('"'):
            paths.add(rule_value(key))
        else:
            patterns.append(re.compile(fnmatch.translate(key)).match)

    def excluded(path, name):
        if path in paths:
            return True
        for match in patterns:
            if match(name) or (name != path and match(path)):
                return True
        return False
    return excluded


def remaining_rows(rows, additions):
    """Apply new exclusions to the existing plan, including hidden descendants."""
    excluded = exclusion_filter(additions)
    kept = []
    blocked = set()
    # The planner emits parents before children, as in a directory walk.
    for row in rows:
        path = row.path.casefold()
        parent, _, name = path.rpartition('/')
        if parent in blocked or excluded(path, name):
            blocked.add(path)
        else:
            kept.append(row)
    return kept
