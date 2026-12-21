#!/usr/bin/env bash
python3 -c '
import json
import re
import shlex
import sys
from pathlib import PurePosixPath

# Keep shell operators distinct from words that quote or escape the same characters.
TOKEN = re.compile(r"""
    (?P<space>[^\S\n]+)
    | (?P<comment>\#[^\n]*)
    | (?P<redirect>(?:[0-9]*(?:<<<|<<-|<<|<>|<&|>>|>\||>&|<|>)|&>>?))
    | (?P<separator>\|&|&&|\|\||[\n;|&()])
    | (?P<word>(?:[^\s;|&()<>"\x27\\]+|\\[\s\S]|"[^"\\]*(?:\\[\s\S][^"\\]*)*"|\x27[^\x27]*\x27)+)
""", re.VERBOSE)
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*=")
INTERPRETER = re.compile(r"(?:ba)?sh|python(?:3(?:\.[0-9]+)?)?")
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}


def shell_commands(command):
    words = []
    redirect = None
    heredocs = []
    position = 0
    while position < len(command):
        token = TOKEN.match(command, position)
        if token is None:
            raise ValueError("could not read Bash command near an unmatched quote or escape")
        position = token.end()
        kind, value = token.lastgroup, token.group()
        if kind == "separator":
            yield words, value
            words = []
            redirect = None
            if value == "\n":
                for delimiter, tabs in heredocs:
                    while position < len(command):
                        line, newline, _ = command[position:].partition("\n")
                        position += len(line) + len(newline)
                        if (line.lstrip("\t") if tabs else line) == delimiter:
                            break
                heredocs.clear()
        elif kind == "redirect":
            redirect = value
        elif kind == "word":
            parts = shlex.split(value.replace("\\\n", ""))
            if redirect:
                if re.fullmatch(r"[0-9]*<<-?", redirect):
                    heredocs.append(("".join(parts), redirect.endswith("-")))
                redirect = None
            else:
                words.extend(parts)
    yield words, ""


def invocation(words):
    position = 0
    while position < len(words):
        word = words[position]
        if not (ASSIGNMENT.match(word) or word in {"!", "if", "then", "elif", "else", "while", "until", "do", "{", "command"}
                or PurePosixPath(word).name == "env"):
            break
        position += 1
    return words[position:]


def git_subcommand(args):
    position = 0
    while position < len(args) and args[position].startswith("-"):
        position += 2 if args[position] in GIT_VALUE_OPTIONS else 1
    return args[position:position + 1]


def long_command(words):
    path, *args = words
    program = PurePosixPath(path).name
    if INTERPRETER.fullmatch(program):
        while args and args[0] in {"-B", "-u", "-e", "-x", "--"}:
            args = args[1:]
        if not args or args[0].startswith("-"):
            return False
        path, *args = args
        program = PurePosixPath(path).name
    if program == "xp.py":
        return bool(args and args[0] in {"story", "free", "sprint"} and "--help" not in args)
    if program == "git":
        return git_subcommand(args) == ["push"]
    return program in {"super-test.sh", "free-acceptance.sh", "proof-e2e.sh", "test-focused-e2e.sh"}


def check():
    payload = json.load(sys.stdin)
    tool_input = payload["tool_input"]
    command = tool_input["command"]
    background = tool_input.get("run_in_background", False)
    if not isinstance(command, str) or not command.strip():
        raise ValueError("Bash tool input needs a nonempty command string")
    if not isinstance(background, bool):
        raise ValueError("run_in_background must be a JSON boolean")
    needs_background = False
    for words, separator in shell_commands(command):
        words = invocation(words)
        if separator == "&" or (words and PurePosixPath(words[0]).name in {"nohup", "disown"}):
            raise ValueError("Use run_in_background on the Bash tool call. Remove nohup, disown or shell &.")
        needs_background |= bool(words and long_command(words))
    if needs_background and not background:
        raise ValueError("Set run_in_background to true on this Bash call.")


try:
    check()
except (KeyError, TypeError, ValueError) as error:
    sys.exit(f"Long runs are tracked background tasks. {error}")
' || exit 2
