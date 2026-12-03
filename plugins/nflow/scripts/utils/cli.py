"""Shared command-line parsing for the tasks/ scripts."""
from utils.errors import NflowError


def parse_opts(rest, allowed, usage):
    """{--flag: value} of `rest` given as flag/value pairs; raises a `usage` error on an odd count or an
    unknown flag."""
    if len(rest) % 2 or not set(rest[::2]) <= set(allowed):
        raise NflowError("usage", usage)
    return dict(zip(rest[::2], rest[1::2]))
