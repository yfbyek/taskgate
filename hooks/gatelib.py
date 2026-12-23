"""Shared code for the taskgate hooks: reading a Bash command to find `git commit`, and the verdict
records kept inside the repository's git directory.

taskgate 两个 hook 共用的代码：从 Bash 命令里找出 `git commit`，以及存在仓库 git 目录里的结论记录。

Standard library only; runs on Python 3.8+.
只用标准库；Python 3.8 以上可运行。
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone

GIT_TIMEOUT = 10  # seconds / 秒
STATE_DIRNAME = "taskgate"
KINDS = ("review", "verify")
LEDGER_PREFIX = ".taskgate/tasks/"


class Unparseable(Exception):
    """The command text could not be split into shell words. 命令文本拆不成 shell 单词。"""


class GateError(Exception):
    """Something the gate needed could not be read or run. 闸门需要的东西读不了或跑不了。"""


# --------------------------------------------------------------------------------------------------
# Shell tokenizer
# Shell 分词
# --------------------------------------------------------------------------------------------------

_BOUNDARY = ";&|"
_REDIRECT = "<>"
_WORD_END = " \t\r\n;&|()<>"
_MAX_NESTING = 50  # levels of $( ) inside $( ); deeper than this is not a real command / 再深就不是正常命令了


class _Loose(str):
    """A word holding an unquoted expansion or glob (`$VAR`, `$(...)`, `*`, `{a,b}`): the shell may turn it
    into several words, or into something else entirely, when the command runs.
    含有不带引号的展开或通配符的单词（`$VAR`、`$(...)`、`*`、`{a,b}`）：命令执行时 shell 可能把它拆成几个词，
    或者变成完全不同的东西。"""


class _Expanded(str):
    """A word holding a quoted expansion (`"$VAR"`, `"$(...)"`): it stays one word, but its text is only
    known when the command runs. `at` is where the first expansion starts in the word.
    含有带引号的展开的单词（`"$VAR"`、`"$(...)"`）：它仍是一个词，但内容要到执行时才知道。`at` 是第一处展开在
    单词里的位置。"""
    at = 0


def _has_expansion(word):
    return isinstance(word, (_Loose, _Expanded))


_ANSI_C = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
           "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}


def _ansi_c_escape(text, i):
    """Decode the escape at `text[i]` (a backslash) inside `$'...'`. Returns (characters, next index).
    解码 `$'...'` 里 `text[i]`（反斜杠）开始的转义。返回（字符，下一个下标）。"""
    c = text[i + 1]
    if c in _ANSI_C:
        return _ANSI_C[c], i + 2
    code, end = None, i + 2
    for lead, base, width in (("x", 16, 2), ("u", 16, 4), ("U", 16, 8)):
        if c == lead:
            j = i + 2
            while j < len(text) and j < i + 2 + width and text[j] in "0123456789abcdefABCDEF":
                j += 1
            if j == i + 2:
                return "\\" + c, i + 2
            code, end = int(text[i + 2:j], base), j
    if c in "01234567":
        j = i + 1
        while j < len(text) and j < i + 4 and text[j] in "01234567":
            j += 1
        code, end = int(text[i + 1:j], 8) % 256, j
    elif c == "c" and i + 2 < len(text):
        code, end = ord(text[i + 2]) & 0x1F, i + 3
    if code is None:
        return "\\" + c, i + 2
    if code == 0 or code > 0x10FFFF:
        # bash drops the rest of the string at a NUL; what the word becomes is not worth guessing.
        # bash 遇到 NUL 会丢掉这个字符串后面的部分；不去猜这个词最后是什么。
        raise Unparseable("NUL or out-of-range escape in $'...'")
    return chr(code), end


def _arithmetic_end(text, at):
    """`text[at:]` starts with `$((`. Index of the last `)` when this is `$(( ... ))`, else None.
    `text[at:]` 以 `$((` 开头。确实是 `$(( ... ))` 时返回最后一个 `)` 的下标，否则返回 None。"""
    depth = 0
    for j in range(at + 1, len(text)):
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                return j if text[j - 1] == ")" else None
    return None


def _heredoc_substitutions(body, level):
    """Command substitutions inside an unquoted here-document body; the shell runs them.
    没加引号的 here-document 正文里的命令替换，shell 会执行它们。"""
    found = []
    k = 0
    while k < len(body):
        c = body[k]
        if c == "\\":
            k += 2
        elif c == "`":
            inner, k = _scan(body, k + 1, "`", level + 1)
            found.append(inner)
        elif c == "$" and body[k + 1:k + 2] == "(":
            end = _arithmetic_end(body, k) if body.startswith("$((", k) else None
            if end is not None:
                k = end + 1
            else:
                inner, k = _scan(body, k + 2, ")", level + 1)
                found.append(inner)
        else:
            k += 1
    return found


def _scan(text, i, closer, level=0):
    """Tokenize `text` from index `i` up to `closer` (")" inside `$( )`, a backtick inside backticks,
    None for the whole text). Returns (tokens, index after the closer).

    A token is (kind, value, subs):
      "word"   one shell word with quotes removed. `subs` holds the token lists of the command
               substitutions inside it. A word whose value is None carries only the substitutions of
               an unquoted here-document body or of a redirection target. A word with an unquoted
               expansion or glob in it is a _Loose string.
      "sep"    a command boundary: ; & | && || ( ) or a newline.
      "redir"  a redirection operator; the word after it is its target.
    Quoted operators stay words. Here-document bodies are consumed as data.

    从下标 `i` 开始给 `text` 分词，到 `closer` 为止（`$( )` 里是 ")"，反引号里是反引号，整段文本是 None）。
    返回（token 列表，closer 之后的下标）。token 是 (kind, value, subs)："word" 是去掉引号的一个单词，
    `subs` 是其中各个命令替换的 token 列表，value 为 None 的 word 只带着没加引号的 here-document 正文里的
    命令替换；"sep" 是命令边界；"redir" 是重定向符，后面那个单词是它的目标。引号里的操作符仍是单词，
    here-document 的正文当数据吃掉。
    """
    if level > _MAX_NESTING:
        raise Unparseable("command substitutions nested too deep")
    out = []
    word = None
    subs = []
    loose = False  # the current word has an unquoted expansion or glob / 当前单词里有不带引号的展开或通配符
    expand_at = None  # where the first quoted expansion starts in the current word / 第一处带引号的展开的位置
    pending = []  # here-documents announced on this line: (delimiter, quoted, strip tabs)
    depth = 0
    n = len(text)

    def flush():
        nonlocal word, subs, loose, expand_at
        if word is not None:
            value = "".join(word)
            if loose:
                value = _Loose(value)
            elif expand_at is not None:
                value = _Expanded(value)
                value.at = expand_at
            out.append(("word", value, subs))
        word = None
        subs = []
        loose = False
        expand_at = None

    def add(chars):
        nonlocal word
        if word is None:
            word = []
        word.extend(chars)

    def substitution(at):
        # text[at] is a backtick, or "$" followed by "(". Returns the index after the substitution.
        # text[at] 是反引号，或者后面跟着 "(" 的 "$"。返回这个替换之后的下标。
        if text.startswith("$((", at):
            end = _arithmetic_end(text, at)
            if end is not None:  # arithmetic, not a command / 是算术，不是命令
                add(text[at:end + 1])
                return end + 1
        if text[at] == "`":
            inner, end = _scan(text, at + 1, "`", level + 1)
        else:
            inner, end = _scan(text, at + 2, ")", level + 1)
        subs.append(inner)
        add("$()")  # keeps the word non-literal / 让这个单词不被当成字面量
        return end

    def heredoc_bodies(at):
        # `at` is the start of the line after the one that announced the here-documents.
        # `at` 是声明 here-document 的那一行之后一行的开头。
        found = []
        for delimiter, quoted, strip_tabs in pending:
            lines = []
            while at < n:
                end = text.find("\n", at)
                line = text[at:n if end < 0 else end]
                at = n if end < 0 else end + 1
                if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                    break
                lines.append(line)
            if not quoted:
                found.extend(_heredoc_substitutions("\n".join(lines), level))
        del pending[:]
        if found:
            out.append(("word", None, found))
        return at

    while i < n:
        c = text[i]
        if c == "`" and closer == "`":
            flush()
            return out, i + 1
        if c == "\\":
            if i + 1 >= n:
                raise Unparseable("trailing backslash")
            if text[i + 1] != "\n":  # backslash-newline is a line continuation / 反斜杠加换行是续行
                add(text[i + 1])
            i += 2
        elif c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise Unparseable("unterminated single quote")
            add(text[i + 1:end])
            i = end + 1
        elif c == "$" and text[i + 1:i + 2] == "'":  # $'...' with backslash escapes / 带反斜杠转义的 $'...'
            add("")
            i += 2
            while True:
                if i >= n:
                    raise Unparseable("unterminated $' quote")
                if text[i] == "\\" and i + 1 < n:
                    decoded, i = _ansi_c_escape(text, i)
                    add(decoded)
                elif text[i] == "'":
                    i += 1
                    break
                else:
                    add(text[i])
                    i += 1
        elif c == '"':
            add("")
            i += 1
            while True:
                if i >= n:
                    raise Unparseable("unterminated double quote")
                d = text[i]
                if d == '"':
                    i += 1
                    break
                if d == "\\" and i + 1 < n and text[i + 1] in '"\\$`\n':
                    if text[i + 1] != "\n":
                        add(text[i + 1])
                    i += 2
                elif d == "`" or d == "$":
                    if expand_at is None:
                        expand_at = len(word)
                    if d == "`" or text[i + 1:i + 2] == "(":
                        i = substitution(i)
                    else:
                        add(d)
                        i += 1
                else:
                    add(d)
                    i += 1
        elif c == "`" or (c == "$" and text[i + 1:i + 2] == "("):
            i = substitution(i)
            loose = True  # unquoted: its output is split into words / 不带引号：输出会被拆成多个词
        elif c in " \t\r":
            flush()
            i += 1
        elif c == "#" and word is None:  # comment to the end of the line / 注释到行尾
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif c == "\n":
            flush()
            i += 1
            if pending:
                i = heredoc_bodies(i)
            out.append(("sep", "\n", []))
        elif c == "(":
            flush()
            depth += 1
            out.append(("sep", "(", []))
            i += 1
        elif c == ")":
            flush()
            if closer == ")" and depth == 0:
                return out, i + 1
            depth = max(0, depth - 1)
            out.append(("sep", ")", []))
            i += 1
        elif c in _BOUNDARY or c in _REDIRECT:
            # `2>` and `1>&2`: the digits are a file descriptor, not an argument.
            # `2>`、`1>&2`：前面的数字是文件描述符，不是参数。
            if c in _REDIRECT and word is not None and "".join(word).isdigit() and not subs:
                word = None
            flush()
            j = i
            while j < n and (text[j] in _BOUNDARY or text[j] in _REDIRECT):
                j += 1
            op = text[i:j]
            if op[-1] in _REDIRECT and text[j:j + 1] == "(":
                # Process substitution, `<( ... )` or `>( ... )`: a command that runs before the one it
                # is an argument of. 进程替换 `<( ... )`、`>( ... )`：先于它所在的命令运行的命令。
                if len(op) > 1:
                    out.append(("redir" if any(ch in _REDIRECT for ch in op[:-1]) else "sep", op[:-1], []))
                inner, i = _scan(text, j + 1, ")", level + 1)
                subs.append(inner)
                add("<()")
                continue
            if op.endswith("<<") and not op.endswith("<<<"):
                # A here-document. Read its delimiter now; its body starts on the next line.
                # here-document：现在读分隔词，正文从下一行开始。
                if any(ch in _BOUNDARY for ch in op):
                    out.append(("sep", op[:-2], []))
                strip_tabs = text[j:j + 1] == "-"
                if strip_tabs:
                    j += 1
                while j < n and text[j] in " \t":
                    j += 1
                delimiter = []
                quoted = False
                while j < n and text[j] not in _WORD_END:
                    if text[j] in "'\"":
                        end = text.find(text[j], j + 1)
                        if end < 0:
                            raise Unparseable("unterminated here-document delimiter")
                        delimiter.append(text[j + 1:end])
                        quoted = True
                        j = end + 1
                    elif text[j] == "\\" and j + 1 < n:
                        delimiter.append(text[j + 1])
                        quoted = True
                        j += 2
                    else:
                        delimiter.append(text[j])
                        j += 1
                if not delimiter:
                    raise Unparseable("here-document without a delimiter")
                pending.append(("".join(delimiter), quoted, strip_tabs))
            else:
                out.append(("redir" if any(ch in _REDIRECT for ch in op) else "sep", op, []))
            i = j
        else:
            if c in "$*?[{":
                loose = True
            add(c)
            i += 1
    if closer is not None:
        raise Unparseable("unterminated command substitution")
    flush()
    return out, n


def tokenize(text):
    """Tokens of a whole shell command. See _scan. 整条 shell 命令的 token，见 _scan。"""
    return _scan(text, 0, None)[0]


# --------------------------------------------------------------------------------------------------
# Finding `git commit`
# 找 `git commit`
# --------------------------------------------------------------------------------------------------

_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "for", "!", "{", "}", "time",
             "esac"}
_LOOPS = {"while", "until", "for"}
_BLOCK_OPEN = {"if", "{", "case"} | _LOOPS
_BLOCK_CLOSE = {"fi", "done", "}", "esac"}
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
# Commands that cannot change what is staged and do not run other commands.
# 不会改动暂存区、也不会去运行别的命令的命令。
_HARMLESS = {"echo", "printf", "cat", "date", "true", "false", ":", "pwd", "test", "[", "[[", "sleep", "set",
             "wait", "grep", "rg", "man", "which", "type", "whereis", "tldr", "help", "ls", "head", "tail", "wc"}
# Programs that run the command given to them, unchanged and at once.
# 原样、立即运行交给它的命令的程序。
_TRANSPARENT = {"env", "command", "builtin", "exec", "nohup", "nice", "ionice", "sudo", "doas", "timeout",
                "stdbuf", "caffeinate", "noglob", "nocorrect", "chronic"}
# Commands that append arguments of their own to the command they run.
# 会给所运行的命令追加参数的命令。
_ARGUMENT_FEEDERS = {"xargs", "find", "parallel"}
# git subcommands that leave the index alone. 不动暂存区的 git 子命令。
_GIT_READONLY = {"status", "log", "show", "diff", "rev-parse", "rev-list", "ls-files", "ls-tree", "write-tree",
                 "cat-file", "blame", "shortlog", "describe", "version", "help", "branch", "tag", "remote", "fetch",
                 "for-each-ref", "reflog", "grep", "check-ignore", "merge-base", "name-rev", "show-ref",
                 "ls-remote", "count-objects", "var", "diff-tree", "diff-index", "diff-files", "whatchanged"}
# git built-ins; an alias cannot replace one, so no alias lookup is needed for them. Add-ons such as
# `git lfs` are not listed: where one is not installed, an alias of that name would run.
# git 内置命令；别名不能覆盖内置命令，所以不用查别名。`git lfs` 这类扩展不在表里：没装的机器上，同名别名会生效。
_GIT_BUILTINS = _GIT_READONLY | {
    "add", "am", "apply", "archive", "bisect", "bundle", "checkout", "cherry-pick", "clean", "clone",
    "commit-graph", "commit-tree", "config", "format-patch", "gc", "init", "merge", "mv", "notes", "pull",
    "push", "rebase", "reset", "restore", "revert", "rm", "stash", "submodule", "switch", "update-index",
    "worktree", "stage", "read-tree", "checkout-index", "update-ref", "symbolic-ref", "hash-object", "fsck",
    "prune", "repack", "pack-refs", "maintenance", "sparse-checkout", "range-diff", "cherry", "rerere",
    "difftool", "mergetool", "filter-branch", "replace", "credential", "annotate", "send-email",
    "request-pull", "bugreport", "show-branch",
}
_MAX_ALIAS_DEPTH = 6
# `git config`: options that only read, and options that change nothing about what a read does.
# `git config`：只读的选项，以及不改变「读」这件事的选项。
_CONFIG_READ_FLAGS = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l"}
_CONFIG_PLAIN_FLAGS = {"--global", "--local", "--system", "--worktree", "-z", "--null", "--name-only",
                       "--show-origin", "--show-scope", "--includes", "--no-includes"}
# Environment variables that decide which configuration, and so which aliases, git reads, or which
# program runs at all. 决定 git 读哪份配置（也就决定有哪些别名）、甚至运行哪个程序的环境变量。
_CONFIG_ENV = {"HOME", "XDG_CONFIG_HOME", "PATH", "GIT_EXEC_PATH"}
# Environment variables that point git at another repository or index.
# 会让 git 指向别的仓库或别的暂存区的环境变量。
_REPO_ENV = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
             "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE"}
_GIT_OPTS_WITH_VALUE = {"--namespace", "--super-prefix", "--config-env"}
_COMMIT_SHORT_WITH_VALUE = set("mFCct")
_COMMIT_LONG_WITH_VALUE = {"--message", "--file", "--author", "--date", "--reuse-message", "--reedit-message",
                           "--fixup", "--squash", "--template", "--cleanup", "--trailer"}
_COMMIT_PARTIAL = ("--patch", "--interactive", "--include", "--only", "--pathspec-from-file")
_PIPES = ("|", "|&")
_GIT_INTERNALS = re.compile(r"(^|/)\.git(/|$)", re.I)


class Attempt(object):
    """One `git commit` found in a command. 命令里找到的一次 `git commit`。

    dir       directory git would run in, or None when it cannot be worked out
              git 会在哪个目录运行；判断不出时是 None
    problems  reasons to refuse it before looking at verdicts (see PROBLEM_TEXT)
              不用看结论就该拒绝的原因（见 PROBLEM_TEXT）
    """

    def __init__(self, directory, problems):
        self.dir = directory
        self.problems = sorted(set(problems))

    def add(self, problem):
        self.problems = sorted(set(self.problems + [problem]))

    def __repr__(self):
        return "Attempt(dir=%r, problems=%r)" % (self.dir, self.problems)


PROBLEM_TEXT = {
    "all": "`git commit -a` commits tracked files as they are on disk, not the staged tree that was reviewed.",
    "pathspec": "`git commit <path>` (also through xargs or find) commits those files as they are on disk, not "
                "the staged tree that was reviewed.",
    "partial": "`--patch`, `--interactive`, `--include`, `--only` and `--pathspec-from-file` choose content at "
               "commit time, so it is not the staged tree that was reviewed.",
    "preceded": "another command in the same Bash call runs before `git commit`, or alongside it (a loop, `&`, "
                "`trap`), and could change what is staged after this check. Run `git commit` as a Bash call of "
                "its own (only `cd` may come first).",
    "override": "GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE, GIT_CONFIG*, HOME, XDG_CONFIG_HOME, PATH, --git-dir, "
                "--work-tree, --bare, --config-env or `-c include.path=...` points git at a repository, index or "
                "configuration this check cannot follow.",
    "unknown-dir": "the directory for the commit depends on a variable, a command substitution, `cd -` or a `cd` "
                   "that may not run. Use `git -C <literal path> commit`, or `cd <literal path> && git commit`.",
    "unparseable": "the command could not be read reliably and may be a commit: an unquoted `$VAR`, `$(...)` or "
                   "glob among the arguments, an expansion inside an option or in the program name, a git "
                   "subcommand held in a variable, a git alias used after the same call changed configuration or "
                   "wrote a file, `env -S`, a wrapper program this check does not know, or quoting it cannot "
                   "follow. Run `git commit` as a plain command of its own, with expansions only in double-quoted "
                   "option values such as `-m \"$MSG\"`.",
    "shell-alias": "the git alias runs a shell command that commits. Use plain `git commit`.",
}


def _plain(text):
    """`text` without quotes, backslashes and line continuations, for loose searches (`g\\it`, `'g'it`).
    去掉引号、反斜杠和续行之后的 `text`，用来做宽松的查找（`g\\it`、`'g'it`）。"""
    return re.sub(r"[\\'\"]", "", text.replace("\\\n", ""))


class _State(object):
    def __init__(self, text, cwd, home, alias_lookup, external_lookup):
        plain = _plain(text)
        self.dir = cwd
        self.home = home
        self.alias_lookup = alias_lookup
        self.external_lookup = external_lookup
        # Whether the call could be a commit however it is spelled: the word appears, or $'...' could
        # spell it in escapes. 这次调用有没有可能是提交：出现了这个词，或者 $'...' 可能用转义拼出它。
        self.may_commit = "commit" in plain or "$'" in text
        self.path_named = re.search(r"\bPATH\b", plain) is not None
        self.prior = False  # a command that could change the index has been seen / 已出现可能改暂存区的命令
        self.wrote_file = False  # a command redirected output into a file / 有命令把输出重定向进了文件
        self.cd_in_chain = False  # the last cd came after `&&` / 最近一次 cd 接在 `&&` 后面
        self.nest = 0  # depth inside if / loop / case / { } / 在 if、循环、case、{ } 里的层数
        self.bare_git = False  # the last git invocation named no subcommand / 最近一次 git 调用没写子命令
        self.attempts = []

    def place(self):
        return self.dir, self.cd_in_chain, self.nest

    def go_back(self, place):
        """Leave a subshell, a substitution or `bash -c`: a cd made inside ends with it.
        离开子 shell、命令替换或 `bash -c`：里面做的 cd 随之结束。"""
        self.dir, self.cd_in_chain, self.nest = place


def _resolve(base, path, home):
    """`path` as git or cd would see it from `base`; None when it is not a literal path.
    从 `base` 看 `path` 是哪里；不是字面路径时返回 None。"""
    for prefix in ("${HOME}", "$HOME"):
        if path == prefix or path.startswith(prefix + "/"):
            path = home + path[len(prefix):]
            break
    if base is None or any(ch in path for ch in "$`*?"):
        return None
    if path == "~":
        path = home
    elif path.startswith("~/"):
        path = os.path.join(home, path[2:])
    elif path.startswith("~"):
        return None
    return os.path.normpath(os.path.join(base, path))


def _commit_flags(args):
    """Problems in the arguments after `git commit`, or None for a commit that will not happen
    (--dry-run, --help). `git commit` 后面的参数有什么问题；不会真的提交时（--dry-run、--help）返回 None。"""
    problems = []
    dry_run = False
    help_only = False
    # `-m $MSG` becomes `-m fix -a` when MSG is "fix -a". `-m $MSG` 在 MSG 是 "fix -a" 时会变成 `-m fix -a`。
    unsure = any(isinstance(arg, _Loose) for arg in args)
    i = 0
    while i < len(args):
        arg = args[i]
        # A quoted expansion is fine as the value of an option (`-m "$MSG"`, `--message="$MSG"`), and
        # not where it could spell the option itself (`"-${X}m"`, `"--$OPT"`).
        # 带引号的展开作为选项的值没问题（`-m "$MSG"`、`--message="$MSG"`），出现在可能拼出选项本身的位置不行
        # （`"-${X}m"`、`"--$OPT"`）。
        at = arg.at if isinstance(arg, _Expanded) else None
        if arg == "--":
            if args[i + 1:]:
                problems.append("pathspec")
            break
        if arg.startswith("--"):
            name = arg.split("=", 1)[0]
            if at is not None and at <= len(name):
                unsure = True
            if name == "--help":
                help_only = True
            if name == "--dry-run":
                dry_run = True
            elif len(name) > len("--no-d") and "--no-dry-run".startswith(name):
                dry_run = False  # a later --no-dry-run turns it back into a real commit / 后面的 --no-dry-run 又变回真提交
            if name == "--all":
                problems.append("all")
            elif any(option.startswith(name) for option in _COMMIT_PARTIAL):  # git accepts abbreviations
                problems.append("partial")
            if name in _COMMIT_LONG_WITH_VALUE and "=" not in arg:
                i += 1
        elif arg.startswith("-") and len(arg) > 1:
            cluster = arg[1:]
            for k, flag in enumerate(cluster):
                if at is not None and at <= k + 1:
                    unsure = True  # this letter comes out of an expansion / 这个字母是展开出来的
                    break
                if flag == "h":
                    help_only = True
                if flag == "a":
                    problems.append("all")
                elif flag in "pio":
                    problems.append("partial")
                if flag in _COMMIT_SHORT_WITH_VALUE:
                    if k == len(cluster) - 1:
                        i += 1  # the value is the next word / 值是下一个单词
                    break
                if flag in "Su":  # optional value attached to the flag / 可选的值紧跟在后面
                    break
        else:
            problems.append("pathspec")
        i += 1
    if unsure:
        # The words git will see are not known, so neither --dry-run nor --help can be relied on.
        # git 实际看到的参数不确定，--dry-run 和 --help 都不能当真。
        return problems + ["unparseable"]
    return None if dry_run or help_only else problems


def _config_reads(rest):
    """Whether `git config <rest>` only reads. Anything not clearly a read counts as a write.
    `git config <rest>` 是不是只读。不能确定是读的都算写。"""
    if any(_has_expansion(arg) or arg in ("-e", "--edit", "edit") for arg in rest):
        return False
    positional = [arg for arg in rest if not arg.startswith("-")]
    leading = rest[:rest.index(positional[0])] if positional else rest
    if positional and positional[0] in ("get", "list"):
        return True
    # A read option counts only before the first name: `git config alias.x 'commit -a' --get` writes.
    # 读取类选项只有写在第一个名字之前才算数：`git config alias.x 'commit -a' --get` 是写。
    if any(arg.split("=", 1)[0] in _CONFIG_READ_FLAGS for arg in leading):
        return True
    return len(positional) <= 1 and all(arg in _CONFIG_PLAIN_FLAGS for arg in rest if arg.startswith("-"))


def _git(args, env_words, state):
    """Handle one `git ...` invocation. 处理一次 `git ...` 调用。"""
    problems = []
    directory = state.dir
    inline_aliases = {}  # from `-c alias.name=value` / 来自 `-c alias.name=value`
    outside_config = False  # configuration, and so aliases, may come from somewhere this check cannot read
    for word in env_words:
        name = word.split("=", 1)[0]
        if name in _REPO_ENV:
            problems.append("override")
        elif name in _CONFIG_ENV or name.startswith("GIT_CONFIG"):
            outside_config = True
    sub, rest, first = None, [], None
    for depth in range(_MAX_ALIAS_DEPTH + 1):  # each round follows one alias / 每一轮展开一层别名
        i = 0
        while i < len(args):
            arg = args[i]
            if arg == "-C":
                directory = _resolve(directory, args[i + 1], state.home) if i + 1 < len(args) else None
                i += 2
            elif arg == "-c":
                setting = args[i + 1] if i + 1 < len(args) else ""
                key = setting.split("=", 1)[0].lower()  # section and key names ignore case / 段名和键名不分大小写
                if _has_expansion(setting) or key.startswith(("include.", "includeif.")):
                    outside_config = True
                elif key.startswith("alias.") and "=" in setting:
                    name = key[len("alias."):]
                    if name.endswith(".command"):  # the `[alias "name"] command = ...` form / 带子段的写法
                        name = name[:-len(".command")]
                    inline_aliases[name] = setting.split("=", 1)[1]
                i += 2
            elif arg in _GIT_OPTS_WITH_VALUE:
                outside_config = outside_config or arg == "--config-env"
                i += 2
            elif arg.startswith("--config-env="):
                outside_config = True
                i += 1
            elif arg in ("--git-dir", "--work-tree"):
                problems.append("override")
                i += 2
            elif arg.startswith(("--git-dir=", "--work-tree=")) or arg == "--bare":
                problems.append("override")
                i += 1
            elif arg.startswith("-"):
                if _has_expansion(arg):  # `git "--$OPT" ...`: which option this is, is not known / 不知道是哪个选项
                    problems.append("unparseable")
                    outside_config = True
                i += 1
            else:
                break
        if i >= len(args):
            state.bare_git = True
            return
        sub, rest = args[i], args[i + 1:]
        if first is None:
            first = sub
        if sub == "commit" or sub in _GIT_BUILTINS:
            break
        if _has_expansion(sub):
            # `git $CMD ...`: the subcommand is only known when the shell runs it.
            # `git $CMD ...`：子命令要等 shell 执行时才知道。
            state.attempts.append(Attempt(directory, problems + ["unparseable"]))
            state.prior = True
            return
        if depth == 0 and not state.path_named and state.external_lookup(sub):
            # A program `git-<name>` exists; git runs it before it looks for an alias of that name.
            # 存在 `git-<name>` 程序；git 会先运行它，不会去找同名别名。
            state.prior = True
            return
        alias = inline_aliases.get(sub.lower())
        if alias is None:
            if directory is None:
                # The alias cannot be looked up, so this may be a commit. 查不了别名，所以它可能是提交。
                state.attempts.append(Attempt(None, problems + ["unknown-dir"]))
                state.prior = True
                return
            alias = state.alias_lookup(directory, sub)
        if not alias:
            break
        if alias.startswith("!"):
            if re.search(r"\bcommit\b", alias):
                state.attempts.append(Attempt(directory, problems + ["shell-alias"]))
            state.prior = True
            return
        try:
            args = shlex.split(alias) + rest
        except ValueError:
            state.attempts.append(Attempt(directory, problems + ["unparseable"]))
            state.prior = True
            return
    else:
        # More alias levels than this check follows. 别名的层数超过了这里会展开的层数。
        state.attempts.append(Attempt(directory, problems + ["unparseable"]))
        state.prior = True
        return

    # When the word after `git` is not a built-in, what it does is decided by alias configuration. This
    # check read that configuration before the call started; if the call may read another one, or may
    # have changed it on the way here, the word may turn out to be a commit.
    # `git` 后面的词不是内置命令时，它做什么由别名配置决定。这里读到的是调用开始之前的配置；如果这次调用读的可能是
    # 另一份配置，或者在走到这里之前可能改过配置，这个词就可能是一次提交。
    doubt = None
    if first != "commit" and first not in _GIT_BUILTINS:
        if outside_config:
            doubt = "override"
        elif state.prior or state.wrote_file:
            doubt = "unparseable"
    if sub == "commit":
        flag_problems = _commit_flags(rest)
        if flag_problems is not None:
            problems.extend(flag_problems)
            if doubt:
                problems.append(doubt)
            if outside_config:
                problems.append("override")
            if directory is None:
                problems.append("unknown-dir")
            if state.prior:
                problems.append("preceded")
            state.attempts.append(Attempt(directory, problems))
            state.prior = True  # a later commit in the same call has a different tree / 同一次调用里再提交，树已不同
            return
    if doubt:
        state.attempts.append(Attempt(directory, problems + [doubt]))
    if sub == "config":
        if not _config_reads(rest):
            state.prior = True  # it sets something, perhaps an alias / 它在写配置，可能是别名
    elif sub != "commit" and sub not in _GIT_READONLY:
        state.prior = True


def _shell(rest, state):
    """`bash -c '...'` and friends: inspect the script. A shell that reads its script from a file or
    from stdin cannot be inspected. `bash -c '...'` 这类：检查脚本。从文件或 stdin 读脚本的 shell 查不了。"""
    for k, arg in enumerate(rest):
        if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
            script = [word for word in rest[k + 1:] if word != "--"]
            if script:
                place = state.place()
                _walk(script[0], state)
                state.go_back(place)
                return
            break
    if state.may_commit:
        state.attempts.append(Attempt(state.dir, ["unparseable"]))
    state.prior = True


def _dispatch(head, rest, env_words, state):
    """Run the handler for a command whose name is `head`. Returns False when `head` is not one this
    module understands. 按命令名 `head` 调对应的处理；不认识这个名字时返回 False。"""
    if head == "git":
        _git(rest, env_words, state)
    elif head in _SHELLS:
        _shell(rest, state)
    elif head == "eval":
        _walk(" ".join(rest), state)
    else:
        return False
    return True


def _env_splits(words):
    """Whether `words` holds an `env` with -S / --split-string, which runs a string as a command line.
    `words` 里有没有带 -S / --split-string 的 `env`（它把一个字符串当命令行执行）。"""
    for k, word in enumerate(words):
        if os.path.basename(word) == "env":
            return any(w.startswith("--s") or (w.startswith("-") and not w.startswith("--") and "S" in w)
                       for w in words[k + 1:])
    return False


def _command(words, state, before=None, after=None):
    """Classify one simple command and update the state. `before` and `after` are the operators on
    either side of it. 判断一条简单命令是什么，并更新状态。`before`、`after` 是它两边的操作符。"""
    # Substitutions run before the command they sit in, in a subshell of their own.
    # 命令替换先于所在的命令执行，而且在自己的子 shell 里。
    for _, subs in words:
        for inner in subs:
            place = state.place()
            _walk_tokens(inner, state)
            state.go_back(place)
    argv = [word for word, _ in words if word is not None]
    env_words = []
    in_branch = False  # inside then / else / do: this command may not run / 在 then、else、do 里：这条命令不一定执行
    i = 0
    while i < len(argv):
        word = argv[i]
        if word in _BLOCK_OPEN:
            state.nest += 1
        elif word in _BLOCK_CLOSE:
            state.nest = max(0, state.nest - 1)
        if _ASSIGN.match(word):
            env_words.append(word)
        elif word in ("then", "else", "elif", "do"):
            in_branch = True
        elif word in _LOOPS:
            state.prior = True  # a loop body runs again after whatever follows it / 循环体会在后面的命令之后再跑
        elif word == "case":
            return  # `case WORD in`: the rest of this line is not a command / 这一行剩下的不是命令
        elif word.startswith("-") and i > 0 and argv[i - 1] == "time":
            pass  # `time -p` / `time -p`
        elif word not in _KEYWORDS:
            break
        i += 1
    if i >= len(argv):
        # Assignments only. HOME, PATH and GIT_* change which configuration or program a later git uses.
        # 只有赋值。HOME、PATH、GIT_* 会改变后面的 git 用哪份配置、哪个程序。
        if any(w.split("=", 1)[0] in _CONFIG_ENV or w.startswith("GIT_") for w in env_words):
            state.prior = True
        return
    head = os.path.basename(argv[i])
    rest = argv[i + 1:]
    if _dispatch(head, rest, env_words, state):
        return
    if head in ("cd", "pushd"):
        if before in _PIPES or after in _PIPES:
            return  # each side of a pipe is a subshell; the cd ends with it / 管道两边各是子 shell，cd 随它结束
        if before == "||" or in_branch or state.nest:
            # The cd may not happen: after `||`, or inside if / loop / case / a function body.
            # 这个 cd 不一定执行：在 `||` 后面，或者在 if、循环、case、函数体里。
            state.dir = None
        elif not rest:
            state.dir = state.home
        elif rest[0] == "-":
            state.dir = None
        else:
            state.dir = _resolve(state.dir, rest[0], state.home)
        # After `a && cd x`, the cd happened only if `a` succeeded. That is still certain for commands
        # joined on by `&&`, and not for anything after another operator.
        # `a && cd x` 里的 cd 只有 `a` 成功才执行。用 `&&` 接在后面的命令仍然可以确定，隔了别的操作符就不行。
        state.cd_in_chain = before == "&&"
    elif head == "popd":
        state.dir = None
    elif head == "trap":
        # The action runs later, after everything else in the call. 动作稍后才执行，在这次调用的其他命令之后。
        start = len(state.attempts)
        if rest:
            _walk(rest[0], state)
        for attempt in state.attempts[start:]:
            attempt.add("preceded")
        state.prior = True
    elif head in _HARMLESS:
        return
    elif state.may_commit and _env_splits(argv[i:]):
        # `env -S 'git commit ...'` runs the string as a command line, with splitting and escapes of
        # env's own. `env -S '...'` 把字符串当命令行执行，拆分和转义规则是 env 自己的。
        state.attempts.append(Attempt(state.dir, ["unparseable"]))
        state.prior = True
    else:
        # Some other program. It may be a wrapper that runs git: env, sudo, xargs, find -exec, ...
        # 别的程序。它可能是个会去运行 git 的包装命令：env、sudo、xargs、find -exec 等。
        for j in range(i + 1, len(argv)):
            name = os.path.basename(argv[j])
            if name == "git" or name in _SHELLS or name == "eval":
                start = len(state.attempts)
                between = argv[i + 1:j]
                state.bare_git = False
                _dispatch(name, argv[j + 1:], env_words + [w for w in between if _ASSIGN.match(w)], state)
                if head in _ARGUMENT_FEEDERS and state.bare_git:
                    # `... | xargs git`: the subcommand itself comes from the input. 子命令本身来自输入。
                    state.attempts.append(Attempt(state.dir, ["unparseable"]))
                for attempt in state.attempts[start:]:
                    if head in _ARGUMENT_FEEDERS:
                        attempt.add("pathspec")
                    elif head not in _TRANSPARENT:
                        # A program this module does not know (a function definition, watch, ssh, ...):
                        # when and where the commit runs is unknown.
                        # 不认识的程序（函数定义、watch、ssh 等）：提交什么时候、在哪里执行都不知道。
                        attempt.add("unparseable")
                    elif head == "env" and any(w in ("-C", "--chdir") or w.startswith("--chdir=") for w in between):
                        attempt.add("unknown-dir")
                break
        else:
            # `$CMD`, `"$G" "$SUB"`, `command $CMD`: the program that runs is named by an expansion.
            # `$CMD`、`"$G" "$SUB"`、`command $CMD`：实际运行的程序名来自展开。
            named_by_expansion = _has_expansion(argv[i]) or (
                head in _TRANSPARENT and any(_has_expansion(w) for w in rest))
            if named_by_expansion and state.may_commit:
                state.attempts.append(Attempt(state.dir, ["unparseable"]))
        state.prior = True


def _walk_tokens(tokens, state):
    current = []
    redirect = None  # the redirection operator whose target comes next / 下一个词是它的目标的重定向符
    writes_config = False  # the current command redirects output into .git/ or to a computed path
    writes_file = False  # the current command redirects output into some other file / 输出重定向进了别的文件
    before = None  # the operator before the current command / 当前命令前面的操作符
    groups = []  # one entry per open "(": the place to go back to, and where its attempts start
    mark = len(state.attempts)  # attempts made by the most recent command or group / 最近一条命令或一组括号的提交

    def run(after):
        nonlocal current, mark, writes_config, writes_file
        if current:
            mark = len(state.attempts)
            _command(current, state, before, after)
            if writes_config:
                state.prior = True  # it may have written git configuration or hooks / 它可能写了 git 的配置或钩子
            if writes_file:
                state.wrote_file = True  # perhaps a configuration file git reads / 写的也许是 git 会读的配置文件
        current = []
        writes_config = False
        writes_file = False

    for kind, value, subs in tokens:
        if kind == "sep":
            run(value)
            redirect = None
            if state.cd_in_chain and value != "&&":
                state.dir = None
                state.cd_in_chain = False
            before = value
            if value == "(":
                groups.append((state.place(), len(state.attempts)))
            elif value == ")":
                if groups:
                    place, mark = groups.pop()
                    state.go_back(place)  # a subshell's cd ends with it / 子 shell 里的 cd 随它结束
            elif value.endswith("&") and not value.endswith("&&") and "|" not in value:
                # Background: it runs alongside whatever follows. 后台运行：和后面的命令同时跑。
                for attempt in state.attempts[mark:]:
                    attempt.add("preceded")
                state.prior = True
        elif kind == "redir":
            redirect = value
        elif redirect is not None:
            # The redirection target: not an argument, but substitutions inside it still run, and
            # output sent into .git/ (or to a path only the shell knows) can change how git behaves.
            # Output into any other file may be writing a configuration file git reads.
            # 重定向的目标：不是参数，但里面的命令替换照样执行；输出写进 .git/（或只有 shell 才知道的路径）
            # 可能改变 git 的行为。写进别的文件，也可能是在写 git 会读的配置文件。
            if subs:
                current.append((None, subs))
            if ">" in redirect and value is not None:
                duplicates_fd = redirect.endswith("&") and (value.isdigit() or value == "-")
                if _GIT_INTERNALS.search(value) or _has_expansion(value) or "$" in value or "`" in value:
                    writes_config = True
                elif not duplicates_fd and not value.startswith("/dev/"):
                    writes_file = True
            redirect = None
        else:
            current.append((value, subs))
    run(None)


def _walk(text, state):
    try:
        tokens = tokenize(text)
    except (Unparseable, RecursionError):  # RecursionError: substitutions nested absurdly deep / 嵌套深得离谱
        if state.may_commit:
            state.attempts.append(Attempt(state.dir, ["unparseable"]))
        state.prior = True
        return
    _walk_tokens(tokens, state)


def git_alias(directory, name):
    """The value of git alias `name` as seen from `directory`, or None. Both spellings are read:
    `alias.<name>` and `alias.<name>.command`.
    从 `directory` 看到的 git 别名的值。两种写法都读：`alias.<name>` 和 `alias.<name>.command`。"""
    for key in ("alias." + name, "alias." + name + ".command"):
        try:
            done = subprocess.run(["git", "-C", directory, "config", "--get", key],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=GIT_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            continue
        value = done.stdout.decode("utf-8", "replace").strip()
        if done.returncode == 0 and value:
            return value
    return None


_exec_path = []  # git's own program directory, looked up once / git 自己的程序目录，只查一次


def git_external(name):
    """Whether a program `git-<name>` exists where git looks for one (PATH and git's exec path).
    git 会去找的地方（PATH 和 git 的 exec path）有没有 `git-<name>` 这个程序。"""
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$", name):
        return False
    program = "git-" + name
    if shutil.which(program):
        return True
    if not _exec_path:
        found = ""
        try:
            done = subprocess.run(["git", "--exec-path"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  timeout=GIT_TIMEOUT)
            if done.returncode == 0:
                found = done.stdout.decode("utf-8", "replace").strip()
        except (OSError, subprocess.SubprocessError):
            pass
        _exec_path.append(found)
    return bool(_exec_path[0]) and os.access(os.path.join(_exec_path[0], program), os.X_OK)


def inspect_command(command, cwd, home=None, alias_lookup=git_alias, external_lookup=git_external):
    """Every `git commit` in a Bash command, in the order it is written.
    一条 Bash 命令里的每一次 `git commit`，按书写顺序。"""
    # Quotes, backslashes and line continuations can split the word (g\it, 'g'it), and $'...' can spell
    # it in escapes. 引号、反斜杠和续行能把这个词拆开（g\it、'g'it），$'...' 还能用转义把它拼出来。
    if not re.search(r"\bgit\b", _plain(command)) and "$'" not in command:
        return []
    state = _State(command, cwd, home or os.path.expanduser("~"), alias_lookup, external_lookup)
    _walk(command, state)
    return state.attempts


# --------------------------------------------------------------------------------------------------
# Repository state and verdict records
# 仓库状态和结论记录
# --------------------------------------------------------------------------------------------------

def run_git(directory, *args):
    """Run git in `directory` and return stdout; raise GateError when it fails.
    在 `directory` 里跑 git，返回标准输出；失败就抛 GateError。"""
    try:
        done = subprocess.run(("git", "-C", directory) + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GateError("could not run git %s: %s" % (" ".join(args), exc))
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise GateError("git %s failed: %s" % (" ".join(args), detail[-1] if detail else "exit %d" % done.returncode))
    return done.stdout.decode("utf-8", "replace")


def staged_tree(directory):
    """Hash of the tree `git commit` would record: the index as it is now.
    `git commit` 会记下的那棵树的哈希，也就是现在的暂存区。"""
    tree = run_git(directory, "write-tree").strip()
    if not re.match(r"^[0-9a-f]{40,64}$", tree):
        raise GateError("git write-tree returned %r" % tree)
    return tree


def state_dir(directory):
    """Where taskgate keeps its records: inside the git directory, shared by all worktrees, never committed.
    taskgate 放记录的地方：在 git 目录里，各个 worktree 共用，不会被提交。"""
    common = run_git(directory, "rev-parse", "--git-common-dir").strip()
    return os.path.join(os.path.normpath(os.path.join(directory, common)), STATE_DIRNAME)


def toplevel(directory):
    return run_git(directory, "rev-parse", "--show-toplevel").strip()


def gate_enabled(directory):
    """Read gate.enabled from <repo>/.taskgate/config.json. No file means enabled; a file that cannot be
    read, or a value that is not true/false, raises GateError.
    读 <仓库>/.taskgate/config.json 的 gate.enabled。没有文件算开启；文件读不了、值不是 true/false 就抛 GateError。"""
    path = os.path.join(toplevel(directory), ".taskgate", "config.json")
    if not os.path.exists(path):
        return True
    try:
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, ValueError) as exc:
        raise GateError("%s cannot be read: %s" % (path, exc))
    if not isinstance(config, dict):
        raise GateError("%s must hold a JSON object" % path)
    gate = config.get("gate", {})
    if not isinstance(gate, dict):
        raise GateError("%s: \"gate\" must be an object" % path)
    enabled = gate.get("enabled", True)
    if not isinstance(enabled, bool):
        raise GateError("%s: gate.enabled must be true or false" % path)
    return enabled


def dirty_paths(directory):
    """Paths whose content on disk differs from what is staged: unstaged edits, untracked files, and
    files flagged assume-unchanged or skip-worktree, whose edits git status does not show.
    The task ledger under .taskgate/tasks/ is left out.
    磁盘内容和暂存区不一样的路径：没暂存的改动、没跟踪的文件，以及标了 assume-unchanged 或 skip-worktree 的文件
    （它们的改动 git status 不显示）。.taskgate/tasks/ 下的任务台账不算。"""
    raw = run_git(directory, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    fields = raw.split("\0")
    out = []
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        index_state, tree_state, path = entry[0], entry[1], entry[3:]
        if index_state in "RC":
            i += 1  # the original path of a rename or copy / 改名或复制的原路径
        if entry[:2] == "??":
            if not path.startswith(LEDGER_PREFIX):
                out.append("untracked: " + path)
        elif tree_state != " ":
            out.append("not staged: " + path)
    # `git ls-files -v` tags: lower case = assume-unchanged, "S" = skip-worktree.
    # `git ls-files -v` 的标记：小写 = assume-unchanged，"S" = skip-worktree。
    for entry in run_git(directory, "ls-files", "-v", "-z").split("\0"):
        if len(entry) > 2 and (entry[0].islower() or entry[0] == "S"):
            out.append("hidden from git status: " + entry[2:])
    return out


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, sort_keys=True)
            out.write("\n")
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def verdict_path(state, tree, kind):
    return os.path.join(state, "verdicts", "%s.%s.json" % (tree, kind))


def write_verdict(state, record):
    _write_json(verdict_path(state, record["tree"], record["kind"]), record)


def read_verdict(state, tree, kind):
    """The recorded verdict for (tree, kind): "PASS", "FAIL", or None when there is none.
    A record that cannot be read raises GateError.
    (tree, kind) 的结论："PASS"、"FAIL"，没有记录时是 None。记录读不了就抛 GateError。"""
    path = verdict_path(state, tree, kind)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError) as exc:
        raise GateError("verdict record %s cannot be read: %s" % (path, exc))
    if (not isinstance(record, dict) or record.get("tree") != tree or record.get("kind") != kind
            or record.get("verdict") not in ("PASS", "FAIL")):
        raise GateError("verdict record %s is not a valid %s record for this tree" % (path, kind))
    return record["verdict"]


def remove_verdict(state, tree, kind):
    try:
        os.unlink(verdict_path(state, tree, kind))
    except OSError:
        pass


def head_commit(directory):
    """The commit HEAD points at, or None in a repository with no commits yet.
    HEAD 指向的提交；仓库还没有提交时是 None。"""
    try:
        return run_git(directory, "rev-parse", "--verify", "--quiet", "HEAD").strip() or None
    except GateError:
        return None


def allowed_path(state):
    return os.path.join(state, "allowed.json")


def write_allowed(state, tree, head):
    """Note the tree the gate has just let a commit through for, for the post-commit check.
    记下闸门刚刚放行的是哪棵树，给提交后的核对用。"""
    _write_json(allowed_path(state), {"tree": tree, "head": head, "time": now()})


def take_allowed(state, keep):
    """Read the note left by write_allowed. `keep(note)` says whether to leave it in place.
    读 write_allowed 留下的记录。`keep(note)` 决定要不要留着它。"""
    try:
        with open(allowed_path(state), encoding="utf-8") as handle:
            note = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(note, dict):
        return None
    if not keep(note):
        try:
            os.unlink(allowed_path(state))
        except OSError:
            pass
    return note


def rejection_path(state, kind):
    return os.path.join(state, "rejected.%s.json" % kind)


def write_rejection(state, kind, data):
    _write_json(rejection_path(state, kind), data)


def read_rejection(state, kind):
    """The last verdict of this kind that the recorder refused, or None. 记录脚本最近一次拒收的这类结论。"""
    try:
        with open(rejection_path(state, kind), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def log_event(state, event):
    """Append one line to the local log. The log is for people; the gate never reads it.
    往本地日志追加一行。日志给人看，闸门不读它。"""
    try:
        os.makedirs(state, exist_ok=True)
        with open(os.path.join(state, "log.jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(event, time=now()), sort_keys=True) + "\n")
    except OSError:
        pass
