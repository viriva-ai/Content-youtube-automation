"""Safe command-line arguments for YouTube ids that may start with a hyphen."""

VALUE_OPTIONS = {"--id", "--item", "--video-dir"}
ID_POSITIONAL_COMMANDS = {"gate", "handoff"}


def safe_args(args):
    """Pass hyphen-leading ids safely to python -m es.

    ["draft", "--id", "-abc"] becomes ["draft", "--id=-abc"].
    ["gate", "-abc"] becomes ["gate", "--", "-abc"].
    """
    args = [str(a) for a in args]
    out = []
    positional = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            out.extend(args[i:])
            break
        if a in VALUE_OPTIONS and i + 1 < len(args):
            v = args[i + 1]
            if v.startswith("-"):
                out.append(f"{a}={v}")
            else:
                out.extend([a, v])
            i += 2
            continue
        if i > 0 and args[0] in ID_POSITIONAL_COMMANDS and a.startswith("-") and a not in ("--no-images", "--skip-download"):
            positional.append(a)
        else:
            out.append(a)
        i += 1
    if positional:
        out += ["--"] + positional
    return out
